import {
  type AgencyAction,
  CONSOLE_GIT_STATUS_PREVIEW,
  projectAgencyEvent,
  TERMINAL_ACTION_STATES,
} from "../agency/state";
import { createControlCommand } from "../protocol/commands";
import { decodeProtocolEvent, ProtocolDecodeError } from "../protocol/decode";
import {
  type ControlCommand,
  type ControlCommandType,
  INITIAL_UI_STATE,
  isVisualizationEvent,
  type ProtocolEvent,
  type UiState,
} from "../protocol/types";
import type { ProtocolTransport, RuntimeScheduler, TransportSession } from "../transport/transport";
import { type ProfileOperation, type ProfileView, parseProfileView } from "./connection-profiles";
import {
  type PreferenceChanges,
  type PreferenceView,
  parsePreferenceView,
} from "./conversation-preferences";
import { acceptsConversationChange, conversationSnapshot } from "./conversations";
import { reduceProtocolEvent, withConnection } from "./reducer";

type Listener = () => void;
type OwnerSettings = "conversation_preferences" | "connection_profiles";

export class VisualizationCoalescer {
  private readonly pending = new Map<string, ProtocolEvent>();
  dropped = 0;

  push(event: ProtocolEvent): void {
    const prior = this.pending.get(event.type);
    if (prior) {
      this.dropped += 1;
      if (event.monotonic_ms <= prior.monotonic_ms) return;
    }
    this.pending.set(event.type, event);
  }

  flush(): ProtocolEvent[] {
    const events = [...this.pending.values()].sort(
      (left, right) => left.monotonic_ms - right.monotonic_ms,
    );
    this.pending.clear();
    return events;
  }
}

export class ProtocolClient {
  private state: UiState = INITIAL_UI_STATE;
  private readonly listeners = new Set<Listener>();
  private readonly coalescer = new VisualizationCoalescer();
  private session?: TransportSession;
  private cancelFrame?: () => void;
  private cancelReconnect?: () => void;
  private readonly commandTimeouts = new Map<string, () => void>();
  private running = false;
  private epoch = 0;
  private awaitingReady = true;
  private replacementContext = false;
  private agency: readonly AgencyAction[] = [];
  private agencySequence = 0;
  private readonly settingsRequests = new Map<
    OwnerSettings,
    {
      id: string;
      sessionId: string;
      type: ControlCommandType;
      finish: (event?: ProtocolEvent, error?: string) => void;
    }
  >();

  constructor(
    private readonly transport: ProtocolTransport,
    private readonly scheduler: RuntimeScheduler,
    private readonly reconnectDelayMs = 600,
  ) {}

  getSnapshot = (): UiState => this.state;
  getAgencySnapshot = (): readonly AgencyAction[] => this.agency;

  async conversationPreferences(
    update?: { expectedRevision: number; changes: PreferenceChanges },
    refreshVoices = false,
  ): Promise<PreferenceView> {
    return this.requestOwnerSettings(
      "conversation_preferences",
      update ? "control.conversation.preferences.set" : "control.conversation.preferences.read",
      update
        ? { expected_revision: update.expectedRevision, changes: update.changes }
        : refreshVoices
          ? { refresh_voices: true }
          : {},
      parsePreferenceView,
    );
  }

  async connectionProfiles(operation: ProfileOperation): Promise<ProfileView> {
    return this.requestOwnerSettings(
      "connection_profiles",
      "control.connection_profiles",
      operation,
      parseProfileView,
    );
  }

  private async requestOwnerSettings<View>(
    key: OwnerSettings,
    type: ControlCommandType,
    payload: Record<string, unknown>,
    decode: (raw: unknown) => View | undefined,
  ): Promise<View> {
    const seat = this.session;
    const sessionId = this.state.sessionId;
    if (
      !this.running ||
      !seat ||
      !sessionId ||
      this.awaitingReady ||
      this.state.connection !== "connected"
    )
      throw new Error("Wait for the current owner connection.");
    if (this.settingsRequests.has(key)) throw new Error("A settings request is already pending.");
    const command = createControlCommand(type, payload, { sessionId });
    return new Promise((resolve, reject) => {
      const cancel = this.scheduler.delay(() => {
        finish(undefined, "Outcome unknown. Refresh before trying again.");
      }, 10_000);
      const finish = (event?: ProtocolEvent, error?: string) => {
        if (this.settingsRequests.get(key)?.id !== command.command_id) return;
        this.settingsRequests.delete(key);
        cancel();
        const view =
          event?.type === "control.acknowledged" ? decode(event.payload[key]) : undefined;
        const rejection = event?.type === "control.rejected" ? event.payload.error : undefined;
        if (view) resolve(view);
        else
          reject(
            new Error(
              error ??
                (key === "connection_profiles" && typeof rejection === "string"
                  ? rejection.slice(0, 500)
                  : "Settings could not be confirmed. Refresh before trying again."),
            ),
          );
      };
      this.settingsRequests.set(key, { id: command.command_id, sessionId, type, finish });
      void Promise.resolve()
        .then(() => {
          if (this.settingsRequests.get(key)?.id === command.command_id) return seat.send(command);
        })
        .catch(() => finish(undefined, "Outcome unknown. Refresh before trying again."));
    });
  }

  closeHistory(): void {
    const read = this.state.historyRead;
    if (!read) return;
    this.commandTimeouts.get(read.requestId)?.();
    this.commandTimeouts.delete(read.requestId);
    this.setState({
      ...this.state,
      historyRead: undefined,
      pendingCommandIds: this.state.pendingCommandIds.filter((id) => id !== read.requestId),
    });
  }
  async inspectHistory(
    targetSessionId: string,
    direction: "latest" | "older" | "newer" = "latest",
  ): Promise<void> {
    const snapshot = this.state.conversation;
    if (
      this.awaitingReady ||
      this.state.connection !== "connected" ||
      !snapshot?.persistent ||
      !snapshot.historyReadable ||
      !this.state.sessionId
    )
      return;
    if (
      targetSessionId !== this.state.sessionId &&
      !snapshot.retained.some((v) => v.id === targetSessionId)
    )
      return;
    const prior = this.state.historyRead;
    let trail: readonly (string | null)[] = [null],
      position = 0;
    if (direction !== "latest") {
      if (!prior || prior.targetSessionId !== targetSessionId || prior.status !== "loaded") return;
      trail = prior.trail;
      position = prior.position;
      if (direction === "older") {
        if (!prior.page?.hasMore || trail.length >= 500) return;
        trail = [...trail.slice(0, position + 1), prior.page.nextCursor];
        position++;
      } else {
        if (position < 1) return;
        position--;
      }
    }
    if (prior) {
      this.commandTimeouts.get(prior.requestId)?.();
      this.commandTimeouts.delete(prior.requestId);
    }
    const command = createControlCommand(
      "control.conversation.history.read",
      {
        target_session_id: targetSessionId,
        runtime_id: snapshot.runtimeId,
        expected_revision: snapshot.revision,
        limit: 20,
        cursor: trail[position],
      },
      { sessionId: this.state.sessionId },
    );
    this.setState({
      ...this.state,
      pendingCommandIds: this.state.pendingCommandIds.filter((id) => id !== prior?.requestId),
      historyRead: {
        requestId: command.command_id,
        targetSessionId,
        runtimeId: snapshot.runtimeId,
        revision: snapshot.revision,
        status: "pending",
        trail,
        position,
      },
    });
    try {
      await this.sendControl(command);
    } catch {
      if (this.state.historyRead?.requestId === command.command_id)
        this.setState({
          ...this.state,
          historyRead: { ...this.state.historyRead, status: "failed" },
        });
    }
  }

  getAgencyReviewContext(): string | undefined {
    if (
      !this.awaitingReady &&
      this.state.connection === "connected" &&
      this.state.capabilityAuthorityActive
    ) {
      return `${this.epoch}:${this.state.capabilityAuthorityEpoch}:${this.state.sessionId}`;
    }
  }

  async executeCapability(
    capability: string,
    args: Record<string, unknown>,
    expectedReviewContext?: string,
  ): Promise<string | undefined> {
    const reviewContext = this.getAgencyReviewContext();
    if (expectedReviewContext !== undefined && expectedReviewContext !== reviewContext) return;
    if (
      capability === CONSOLE_GIT_STATUS_PREVIEW &&
      (this.awaitingReady ||
        this.state.connection !== "connected" ||
        !this.state.capabilityAuthorityActive ||
        !this.state.consoleGitStatusPreview)
    )
      return;
    if (this.agency.filter((action) => !TERMINAL_ACTION_STATES.has(action.state)).length >= 4)
      return;
    const command = createControlCommand(
      "control.capability.execute",
      { capability, arguments: args, sequence: ++this.agencySequence },
      {},
    );
    const retained = [...this.agency];
    if (retained.length >= 64) {
      const oldestTerminal = retained.findIndex((action) =>
        TERMINAL_ACTION_STATES.has(action.state),
      );
      if (oldestTerminal >= 0) retained.splice(oldestTerminal, 1);
    }
    this.agency = [
      ...retained,
      { id: command.command_id, capability, state: "queued", reviewContext },
    ];
    const epoch = this.epoch;
    const connected = this.state.connection === "connected";
    for (const listener of this.listeners) listener();
    try {
      await this.sendControl(command);
    } catch {
      this.agency = this.agency.map((action) =>
        action.id === command.command_id &&
        epoch === this.epoch &&
        !TERMINAL_ACTION_STATES.has(action.state)
          ? {
              ...action,
              state: connected ? "uncertain" : "failed",
              output: connected
                ? "Submission outcome not confirmed. Check before repeating an action."
                : "Request was not sent: Sam is disconnected.",
            }
          : action,
      );
      for (const listener of this.listeners) listener();
    }
    return command.command_id;
  }

  async reviewConsoleCapability(requestId: string, approved: boolean): Promise<void> {
    if (
      this.awaitingReady ||
      this.state.connection !== "connected" ||
      !this.state.capabilityAuthorityActive ||
      !this.state.consoleGitStatusPreview
    )
      return;
    const pending = this.agency.find((action) => action.id === requestId);
    if (
      pending?.capability !== CONSOLE_GIT_STATUS_PREVIEW ||
      pending.state !== "awaiting_review" ||
      !pending.review ||
      pending.reviewCommandId ||
      pending.retired
    )
      return;
    const command = createControlCommand(
      "control.capability.review",
      { request_id: requestId, review_id: pending.review.id, approved },
      {},
    );
    this.agency = this.agency.map((action) =>
      action === pending ? { ...action, reviewCommandId: command.command_id } : action,
    );
    try {
      await this.sendControl(command);
    } catch {
      this.clearConsoleDecision(command.command_id);
      for (const listener of this.listeners) listener();
    }
  }

  private clearConsoleDecision(commandId: unknown): void {
    if (typeof commandId !== "string") return;
    this.agency = this.agency.map((action) =>
      action.reviewCommandId === commandId
        ? {
            ...action,
            reviewCommandId: undefined,
            output: "Review could not be confirmed. Check the action before trying again.",
          }
        : action,
    );
  }

  async cancelCapability(requestId: string): Promise<void> {
    try {
      await this.sendControl(
        createControlCommand("control.capability.cancel", { request_id: requestId }, {}),
      );
    } catch {
      this.agency = this.agency.map((action) =>
        action.id === requestId && !TERMINAL_ACTION_STATES.has(action.state)
          ? { ...action, output: "Cancellation could not be sent; reconnect or try again." }
          : action,
      );
      for (const listener of this.listeners) listener();
    }
  }

  private retireAgency(): void {
    this.agency = this.agency.map((action) =>
      action.capability.startsWith("memory.")
        ? { ...action, state: "cancelled", output: undefined, result: undefined }
        : TERMINAL_ACTION_STATES.has(action.state) && action.state !== "uncertain"
          ? action
          : {
              ...action,
              state: "uncertain",
              retired: true,
              review: undefined,
              reviewCommandId: undefined,
              output:
                "Owner connection retired; outcome not confirmed. Check before repeating an action.",
            },
    );
  }

  subscribe = (listener: Listener): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  async sendControl(command: ControlCommand): Promise<void> {
    if (!this.running || !this.session || this.state.connection !== "connected") {
      throw new Error("Sam core is offline");
    }
    if (this.state.pendingCommandIds.includes(command.command_id))
      throw new Error("Control command is already pending");
    const epoch = this.epoch;
    const discoveryCommand =
      command.type === "control.providers.rescan" ||
      command.type === "control.model.select" ||
      command.type === "control.model.unload";
    const priorDiscoveryId = discoveryCommand ? this.state.providerDiscovery.requestId : undefined;
    if (priorDiscoveryId) {
      this.commandTimeouts.get(priorDiscoveryId)?.();
      this.commandTimeouts.delete(priorDiscoveryId);
    }
    this.setState({
      ...this.state,
      pendingCommandIds: [
        ...this.state.pendingCommandIds.filter((id) => id !== priorDiscoveryId),
        command.command_id,
      ],
      protocolError: undefined,
      ...(command.type === "control.user_message.submit"
        ? { pendingUserMessageId: command.command_id }
        : {}),
      ...(command.type === "control.application.quit"
        ? { pendingShutdownId: command.command_id }
        : {}),
      ...(discoveryCommand
        ? {
            providerDiscovery: { status: "scanning" as const, requestId: command.command_id },
            startupLifecycle: "scanning" as const,
          }
        : {}),
    });
    this.commandTimeouts.set(
      command.command_id,
      this.scheduler.delay(() => {
        this.commandTimeouts.delete(command.command_id);
        if (
          !this.running ||
          epoch !== this.epoch ||
          !this.state.pendingCommandIds.includes(command.command_id)
        )
          return;
        if (command.type === "control.capability.execute") {
          this.agency = this.agency.map((action) =>
            action.id === command.command_id && !TERMINAL_ACTION_STATES.has(action.state)
              ? {
                  ...action,
                  state: "uncertain",
                  output: action.capability.startsWith("memory.")
                    ? "Memory outcome not confirmed; cancellation requested. Refresh before repeating a mutation; cancellation does not undo committed work."
                    : "Action admission not confirmed. Outcome unknown; check before repeating an action.",
                }
              : action,
          );
          if (String(command.payload.capability).startsWith("memory."))
            void this.cancelCapability(command.command_id);
        }
        this.setState({
          ...this.state,
          pendingCommandIds: this.state.pendingCommandIds.filter((id) => id !== command.command_id),
          protocolError: "Sam did not confirm the control command in time.",
          ...(this.state.historyRead?.requestId === command.command_id
            ? { historyRead: { ...this.state.historyRead, status: "failed" as const } }
            : {}),
          ...(this.state.pendingUserMessageId === command.command_id
            ? { pendingUserMessageId: undefined }
            : {}),
          ...(this.state.pendingShutdownId === command.command_id
            ? { pendingShutdownId: undefined }
            : {}),
          ...(discoveryCommand
            ? {
                providerDiscovery: {
                  status: "failed" as const,
                  requestId: command.command_id,
                  reason: "The scan did not start in time.",
                },
                startupLifecycle: "blocked" as const,
              }
            : {}),
        });
      }, 30_000),
    );
    try {
      await this.session.send(command);
    } catch (error) {
      this.commandTimeouts.get(command.command_id)?.();
      this.commandTimeouts.delete(command.command_id);
      if (
        !this.running ||
        epoch !== this.epoch ||
        !this.state.pendingCommandIds.includes(command.command_id) ||
        (discoveryCommand && this.state.providerDiscovery.requestId !== command.command_id)
      )
        return;
      const message = error instanceof Error ? error.message : "control command failed";
      this.setState({
        ...this.state,
        pendingCommandIds: this.state.pendingCommandIds.filter(
          (commandId) => commandId !== command.command_id,
        ),
        protocolError: message,
        ...(this.state.pendingUserMessageId === command.command_id
          ? { pendingUserMessageId: undefined }
          : {}),
        ...(this.state.pendingShutdownId === command.command_id
          ? { pendingShutdownId: undefined }
          : {}),
        ...(discoveryCommand
          ? {
              providerDiscovery: {
                status: "failed" as const,
                requestId: command.command_id,
                reason: message,
              },
              startupLifecycle: "blocked" as const,
            }
          : {}),
      });
      throw error;
    }
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    this.connect();
  }

  stop(): void {
    if (!this.running) return;
    this.running = false;
    this.retireAgency();
    this.epoch += 1;
    this.clearVisualization();
    this.cancelReconnect?.();
    this.clearCommandTimeouts();
    this.cancelReconnect = undefined;
    void this.session?.close();
    this.session = undefined;
    this.setState(withConnection(this.state, "offline"));
  }

  private connect(): void {
    if (!this.running) return;
    const epoch = ++this.epoch;
    this.replacementContext = Boolean(this.state.sessionId);
    this.awaitingReady = true;
    this.setState(withConnection(this.state, "connecting"));
    void this.transport
      .connect({
        onEvent: (raw) => {
          if (this.running && epoch === this.epoch) this.receive(raw);
        },
        onDisconnect: () => {
          if (this.running && epoch === this.epoch) this.disconnect(epoch);
        },
      })
      .then((session) => {
        if (!this.running || epoch !== this.epoch) {
          void session.close();
          return;
        }
        this.session = session;
        // A replacement transport does not make the previous context current.
        // Initial context-free transport setup retains its existing behavior.
        if (!this.awaitingReady || !this.replacementContext)
          this.setState({ ...withConnection(this.state, "connected"), protocolError: undefined });
      })
      .catch((error: unknown) => {
        if (!this.running || epoch !== this.epoch) return;
        this.clearVisualization();
        const message = error instanceof Error ? error.message : "transport connection failed";
        this.setState({ ...withConnection(this.state, "offline"), protocolError: message });
        this.scheduleReconnect();
      });
  }

  private disconnect(epoch: number): void {
    if (epoch !== this.epoch) return;
    this.epoch += 1;
    this.clearVisualization();
    this.retireAgency();
    this.clearCommandTimeouts();
    void this.session?.close();
    this.session = undefined;
    this.setState(withConnection(this.state, "offline"));
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    this.cancelReconnect?.();
    this.cancelReconnect = this.scheduler.delay(() => {
      this.cancelReconnect = undefined;
      this.connect();
    }, this.reconnectDelayMs);
  }

  private receive(raw: unknown): void {
    let event: ProtocolEvent;
    try {
      event = decodeProtocolEvent(raw);
    } catch (error) {
      const message =
        error instanceof ProtocolDecodeError ? error.message : "invalid protocol event";
      this.setState({ ...this.state, protocolError: message });
      return;
    }
    if (this.awaitingReady && this.replacementContext && event.type !== "system.ready") return;
    if (event.type === "conversation.changed") {
      if (!acceptsConversationChange(this.state, event)) return;
      const reduced = reduceProtocolEvent(this.state, event);
      if (reduced === this.state) return;
      this.clearCommandTimeouts();
      this.coalescer.flush();
      this.setState({
        ...reduced,
        pendingCommandIds: [],
        pendingUserMessageId: undefined,
        protocolError: undefined,
      });
      return;
    }
    if (event.type === "system.ready") {
      const saved = conversationSnapshot(event);
      if (!saved && (event.payload.conversation !== undefined || this.state.conversation)) {
        this.setState({
          ...this.state,
          protocolError: "Invalid conversation snapshot; reconnect to the current core.",
        });
        return;
      }
      const changedContext =
        saved &&
        this.state.conversation &&
        (saved.conversation.runtimeId !== this.state.conversation.runtimeId ||
          event.session_id !== this.state.sessionId);
      if (changedContext && !this.awaitingReady) return;
      const reduced = reduceProtocolEvent(this.state, event);
      if (reduced === this.state) return;
      this.awaitingReady = false;
      if (changedContext) {
        this.clearCommandTimeouts();
        this.coalescer.flush();
      }
      this.setState(
        changedContext
          ? {
              ...reduced,
              pendingCommandIds: [],
              pendingUserMessageId: undefined,
              protocolError: undefined,
            }
          : reduced,
      );
      return;
    }
    // A rejected session must not cancel current command timers before the
    // reducer can reject its presentation data. Socket epochs remain separate.
    if (
      event.type !== "system.ready" &&
      this.state.sessionId &&
      event.session_id &&
      event.session_id !== this.state.sessionId
    )
      return;
    if (
      (event.type === "control.acknowledged" || event.type === "control.rejected") &&
      (event.payload.command_type === "control.conversation.preferences.read" ||
        event.payload.command_type === "control.conversation.preferences.set" ||
        event.payload.command_type === "control.connection_profiles")
    ) {
      const key =
        event.payload.command_type === "control.connection_profiles"
          ? "connection_profiles"
          : "conversation_preferences";
      const pending = this.settingsRequests.get(key);
      if (
        pending &&
        event.session_id === pending.sessionId &&
        event.payload.command_id === pending.id &&
        event.payload.command_type === pending.type
      ) {
        pending.finish(event);
      }
      return;
    }
    if (
      (event.type === "control.acknowledged" || event.type === "control.rejected") &&
      event.payload.command_type === "control.conversation.history.read"
    ) {
      const reduced = reduceProtocolEvent(this.state, event);
      if (reduced === this.state) return;
      const id = String(event.payload.command_id);
      this.commandTimeouts.get(id)?.();
      this.commandTimeouts.delete(id);
      this.setState(reduced);
      return;
    }
    if (event.type === "capability.state") {
      const projected = projectAgencyEvent(this.agency, event);
      if (projected === this.agency) return;
      this.agency = projected;
      const id = event.payload.request_id;
      if (typeof id === "string" && TERMINAL_ACTION_STATES.has(String(event.payload.state))) {
        this.commandTimeouts.get(id)?.();
        this.commandTimeouts.delete(id);
        this.setState({
          ...this.state,
          pendingCommandIds: this.state.pendingCommandIds.filter((pending) => pending !== id),
        });
      } else for (const listener of this.listeners) listener();
      return;
    }
    if (event.type === "control.ack" || event.type === "control.acknowledged") {
      this.agency = this.agency.map((action) =>
        action.id === event.payload.command_id && !TERMINAL_ACTION_STATES.has(action.state)
          ? { ...action, acknowledged: true }
          : action,
      );
    }
    if (event.type === "control.rejected") {
      if (event.payload.command_type === "control.capability.review")
        this.clearConsoleDecision(event.payload.command_id);
      const completedAction = this.agency.find((action) => action.id === event.payload.command_id);
      if (
        completedAction &&
        (completedAction.retired ||
          (TERMINAL_ACTION_STATES.has(completedAction.state) &&
            completedAction.state !== "uncertain"))
      )
        return;
      this.agency = this.agency.map((action) =>
        action.id === event.payload.command_id &&
        !action.retired &&
        (!TERMINAL_ACTION_STATES.has(action.state) || action.state === "uncertain")
          ? {
              ...action,
              state: "denied",
              output: action.capability.startsWith("memory.")
                ? String(event.payload.error ?? "Request rejected").slice(0, 500)
                : "Sam rejected this request. Review the selected action and its inputs.",
            }
          : action,
      );
      if (completedAction) for (const listener of this.listeners) listener();
    }
    if (!isVisualizationEvent(event.type)) {
      const terminalDiscoveryId =
        event.type === "provider.discovery" &&
        ["ready", "blocked", "failed", "unloaded"].includes(String(event.payload.state)) &&
        typeof event.payload.request_id === "string" &&
        event.payload.request_id === this.state.providerDiscovery.requestId
          ? event.payload.request_id
          : undefined;
      const terminalTurnId =
        (event.type === "turn.committed" ||
          (event.type === "transcript.final" &&
            event.payload.role === "user" &&
            event.payload.candidate !== true) ||
          event.type === "model.cancelled" ||
          event.type === "component.error") &&
        (!event.session_id || !this.state.sessionId || event.session_id === this.state.sessionId) &&
        typeof event.payload.command_id === "string" &&
        (this.state.pendingCommandIds.includes(event.payload.command_id) ||
          this.state.pendingUserMessageId === event.payload.command_id)
          ? event.payload.command_id
          : undefined;
      const acknowledgementId =
        (event.type === "control.acknowledged" || event.type === "control.rejected") &&
        typeof event.payload.command_id === "string" &&
        this.state.pendingCommandIds.includes(event.payload.command_id)
          ? event.payload.command_id
          : undefined;
      const reduced = reduceProtocolEvent(this.state, event);
      // A superseded turn's event is stale for conversation display, but it
      // still retires the command that submitted that turn.
      const terminalCommandId = terminalDiscoveryId ?? terminalTurnId ?? acknowledgementId;
      const endsTypedRequest =
        this.state.pendingUserMessageId === terminalCommandId &&
        (terminalTurnId !== undefined || event.type === "control.rejected");
      if (terminalCommandId) {
        this.commandTimeouts.get(terminalCommandId)?.();
        this.commandTimeouts.delete(terminalCommandId);
      }
      this.setState(
        terminalCommandId
          ? {
              ...reduced,
              pendingCommandIds: reduced.pendingCommandIds.filter((id) => id !== terminalCommandId),
              ...(endsTypedRequest ? { pendingUserMessageId: undefined } : {}),
              ...(endsTypedRequest &&
              reduced === this.state &&
              ["component.error", "model.cancelled", "control.rejected"].includes(event.type)
                ? {
                    protocolError:
                      event.type === "model.cancelled"
                        ? "The request was cancelled before its turn was committed. You can send another request."
                        : "The request failed before its turn was committed. You can retry.",
                  }
                : {}),
            }
          : reduced,
      );
      if (this.state.applicationStopped) this.stop();
      return;
    }
    this.coalescer.push(event);
    if (!this.cancelFrame) {
      const epoch = this.epoch;
      this.cancelFrame = this.scheduler.frame(() => {
        if (!this.running || epoch !== this.epoch) return;
        this.cancelFrame = undefined;
        let state = this.state;
        for (const pending of this.coalescer.flush()) state = reduceProtocolEvent(state, pending);
        this.setState({ ...state, droppedVisualizationEvents: this.coalescer.dropped });
      });
    }
  }

  private clearVisualization(): void {
    this.cancelFrame?.();
    this.cancelFrame = undefined;
    this.coalescer.flush();
  }

  private clearCommandTimeouts(): void {
    for (const request of this.settingsRequests.values()) {
      request.finish(undefined, "Connection changed. Refresh to check saved settings.");
    }
    for (const cancel of this.commandTimeouts.values()) cancel();
    this.commandTimeouts.clear();
  }

  private setState(state: UiState): void {
    if (state.sessionId !== this.state.sessionId) {
      for (const request of this.settingsRequests.values()) {
        request.finish(undefined, "Conversation changed. Refresh to check saved settings.");
      }
    }
    const read = state.historyRead;
    if (
      read &&
      (state.sessionId !== this.state.sessionId ||
        state.conversation?.runtimeId !== read.runtimeId ||
        state.conversation.revision !== read.revision)
    ) {
      this.commandTimeouts.get(read.requestId)?.();
      this.commandTimeouts.delete(read.requestId);
      state = {
        ...state,
        historyRead: undefined,
        pendingCommandIds: state.pendingCommandIds.filter((id) => id !== read.requestId),
      };
    }
    if (state === this.state) return;
    if (this.state.capabilityAuthorityActive && !state.capabilityAuthorityActive) {
      const owned = new Set(this.agency.map((action) => action.id));
      for (const id of owned) {
        this.commandTimeouts.get(id)?.();
        this.commandTimeouts.delete(id);
      }
      this.retireAgency();
      state = {
        ...state,
        pendingCommandIds: state.pendingCommandIds.filter((id) => !owned.has(id)),
      };
    }
    this.state = state;
    for (const listener of this.listeners) listener();
  }
}
