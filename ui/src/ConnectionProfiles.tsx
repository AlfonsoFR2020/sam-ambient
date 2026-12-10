import { useCallback, useEffect, useId, useRef, useState } from "react";
import type { UiState } from "./protocol/types";
import type { ProtocolClient } from "./state/client";
import {
  type LocalAdapter,
  localAdapters,
  type ProfileOperation,
  type ProfileView,
} from "./state/connection-profiles";
import { hasCurrentRuntimeSnapshot } from "./status";

export function ConnectionProfiles({ client, state }: { client: ProtocolClient; state: UiState }) {
  const id = useId();
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<ProfileView>();
  const [busy, setBusy] = useState(false);
  const [name, setName] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [message, setMessage] = useState("");
  const pending = useRef(false);
  const lastRefresh = useRef("");
  const ready = hasCurrentRuntimeSnapshot(state);
  const discovery = state.providerDiscovery;
  const switching = view?.attempt?.status === "switching" || discovery.status === "scanning";
  const activeResponse = Boolean(state.generationId || state.playbackGenerationId);
  const selected = view?.profiles.find((item) => item.id === selectedId);
  const active = view?.profiles.find((item) => item.id === view.active_id);
  const effective =
    ready &&
    view?.effective_local?.provider === state.provider &&
    view?.effective_local?.model === state.model
      ? view?.effective_local
      : undefined;
  const refreshKey = `${discovery.status}:${discovery.requestId}:${state.provider}:${state.model}`;

  const request = useCallback(
    async (operation: ProfileOperation) => {
      if (!ready || pending.current) return;
      pending.current = true;
      setBusy(true);
      if (operation.operation !== "read") setMessage("");
      try {
        const result = await client.connectionProfiles(operation);
        setView(result);
        if (operation.operation === "save") {
          setName("");
          setMessage("Connection profile saved.");
        } else if (operation.operation === "rename") {
          setMessage("Connection profile renamed.");
        } else if (operation.operation === "create_local" || operation.operation === "edit_local") {
          setMessage(
            "Local settings saved. Activate the profile to check its inventory and use them.",
          );
          lastRefresh.current = "";
        } else if (operation.operation === "delete") {
          setSelectedId("");
          setName("");
          setConfirmDelete(false);
          setMessage("Connection profile removed.");
        }
      } catch (error) {
        setMessage(error instanceof Error ? error.message : "Connection profiles are unavailable.");
      } finally {
        pending.current = false;
        setBusy(false);
      }
    },
    [client, ready],
  );

  useEffect(() => {
    if (!open || !ready || busy || discovery.status === "scanning") return;
    if (lastRefresh.current === refreshKey) return;
    lastRefresh.current = refreshKey;
    void request({ operation: "read" });
  }, [busy, discovery.status, open, ready, refreshKey, request]);

  const outcome = view?.attempt;
  return (
    <details
      className="controls__conversation-preferences"
      onToggle={(event) => {
        lastRefresh.current = "";
        setOpen(event.currentTarget.open);
      }}
    >
      <summary>Connection profiles</summary>
      <fieldset className="controls__sessions" disabled={!ready || busy}>
        <legend>Saved local routes</legend>
        <output aria-live="polite">
          {!ready
            ? "Active profile status unavailable."
            : active
              ? `${active.name} is active.`
              : "No saved profile is active."}
        </output>
        {effective && (
          <p>
            Effective local route: <code>{effective.origin}</code> · <code>{effective.model}</code>
          </p>
        )}
        {effective?.inventory_identity && (
          <p>
            {effective.inventory_identity === "ollama_digest"
              ? "Exact alias and inventory digest confirmed. Loaded state is unknown."
              : effective.inventory_identity === "lm_loaded_instance"
                ? "Exact alias and loaded chat instance confirmed. Model digest is unavailable."
                : "Exact advertised alias confirmed. Loaded state and model digest are unavailable."}
          </p>
        )}
        {effective?.options && effective.provider !== "openai-compatible" && (
          <p>
            Request overrides · Temperature {effective.options.temperature ?? "Inherited"} ·
            Response tokens{" "}
            {effective.options.num_predict ?? effective.options.max_tokens ?? "Inherited"}.
          </p>
        )}
        {effective?.inventory_identity === "lm_loaded_instance" && (
          <p>
            Model context capacity {effective.max_context ?? "Unknown"} · Loaded context{" "}
            {effective.loaded_context ?? "Unknown"} · Tool training reported as{" "}
            {effective.trained_for_tools == null
              ? "Unknown"
              : effective.trained_for_tools
                ? "Yes"
                : "No"}
            .
          </p>
        )}
        {effective?.saved_changes_pending && <p>Saved changes await activation.</p>}
        <button
          type="button"
          onClick={() => {
            setMessage("");
            void request({ operation: "read" });
          }}
        >
          Refresh profiles
        </button>
        {!ready && <small>Reconnect to view and use profiles.</small>}
        {view && !view.persistent && <small>Profile storage is unavailable.</small>}
        {view?.persistent && (
          <>
            <label htmlFor={`${id}-profile`}>Saved profiles</label>
            <select
              id={`${id}-profile`}
              value={selected?.id ?? ""}
              onChange={(event) => {
                const item = view.profiles.find((item) => item.id === event.currentTarget.value);
                setSelectedId(item?.id ?? "");
                setName(item?.name ?? "");
                setConfirmDelete(false);
              }}
            >
              <option value="">
                {view.profiles.length ? "Choose a profile" : "No saved profiles"}
              </option>
              {view.profiles.map((item) => (
                <option key={item.id} value={item.id}>
                  {item.name}
                </option>
              ))}
            </select>
            {selected && (
              <>
                <small>{`${selected.provider} · ${selected.model}`}</small>
                {selected.endpoint && <small>Saved endpoint · {selected.endpoint}</small>}
                <button
                  type="button"
                  disabled={!view.can_activate || switching || activeResponse}
                  onClick={() => void request({ operation: "activate", id: selected.id })}
                >
                  Activate profile
                </button>
                {activeResponse && <small>Finish the current response to switch profiles.</small>}
              </>
            )}
            <label htmlFor={`${id}-name`}>Profile name</label>
            <input
              id={`${id}-name`}
              type="text"
              maxLength={60}
              value={name}
              onChange={(event) => setName(event.currentTarget.value)}
            />
            {selected ? (
              <>
                <button
                  type="button"
                  disabled={!name.trim() || name.trim() === selected.name}
                  onClick={() => void request({ operation: "rename", id: selected.id, name })}
                >
                  Rename profile
                </button>
                <button
                  type="button"
                  disabled={switching}
                  onClick={() =>
                    confirmDelete
                      ? void request({ operation: "delete", id: selected.id })
                      : setConfirmDelete(true)
                  }
                >
                  {confirmDelete ? `Confirm removal of ${selected.name}` : "Remove profile"}
                </button>
                {confirmDelete && (
                  <button type="button" onClick={() => setConfirmDelete(false)}>
                    Keep profile
                  </button>
                )}
              </>
            ) : (
              <button
                type="button"
                disabled={!view.can_save || switching || !name.trim()}
                onClick={() => void request({ operation: "save", name })}
              >
                Save current local route
              </button>
            )}
            {view.configured_adapters &&
              (!selected || view.configured_adapters[selected.provider]) && (
                <ConfiguredSettings
                  key={`${selected?.id}:${selected?.endpoint}:${selected?.model}:${selected?.temperature}:${selected?.response_tokens}`}
                  selected={selected}
                  name={name}
                  apply={request}
                  adapters={view.configured_adapters}
                />
              )}
          </>
        )}
      </fieldset>
      <output>
        {message ||
          (outcome?.status === "switching"
            ? "Checking the saved endpoint and model…"
            : outcome?.status === "unavailable" || outcome?.status === "failed"
              ? outcome.message
              : "")}
      </output>
    </details>
  );
}

function ConfiguredSettings({
  selected,
  name,
  apply,
  adapters,
}: {
  selected?: ProfileView["profiles"][number];
  name: string;
  apply: (op: ProfileOperation) => Promise<void>;
  adapters: NonNullable<ProfileView["configured_adapters"]>;
}) {
  const [provider, setProvider] = useState<LocalAdapter>(selected?.provider ?? "ollama");
  const [endpoint, setEndpoint] = useState(selected?.endpoint ?? "");
  const [model, setModel] = useState(selected?.model ?? "");
  const [temperature, setTemperature] = useState(String(selected?.temperature ?? ""));
  const [tokens, setTokens] = useState(String(selected?.response_tokens ?? ""));
  const capabilities = adapters[provider];
  return (
    <details>
      <summary>{selected ? "Configure local route" : "Create configured local route"}</summary>
      <p>
        Use a trusted, already running local service. Saving leaves inventory and the active route
        untouched.
      </p>
      {!selected && (
        <label>
          Local adapter{" "}
          <select
            value={provider}
            onChange={(e) => {
              const value = localAdapters.find((adapter) => adapter === e.target.value);
              if (value) {
                setProvider(value);
                setEndpoint("");
                setTemperature("");
                setTokens("");
              }
            }}
          >
            {localAdapters
              .filter((adapter) => adapters[adapter])
              .map((adapter) => (
                <option key={adapter} value={adapter}>
                  {adapter}
                </option>
              ))}
          </select>
        </label>
      )}
      {provider === "lm-studio" && (
        <p>
          Load the exact chat instance in LM Studio before activation. Sam checks its v1 model
          inventory.
        </p>
      )}
      {provider === "openai-compatible" && (
        <p>
          Temperature and token overrides are unavailable for unspecified compatible backends. The
          service must advertise the exact local alias.
        </p>
      )}
      <label>
        Numeric loopback origin{" "}
        <input
          type="text"
          value={endpoint}
          maxLength={48}
          placeholder={
            provider === "ollama" ? "http://127.0.0.1:11434" : "http://127.0.0.1:1234/v1"
          }
          onChange={(e) => setEndpoint(e.target.value)}
        />
      </label>
      <label>
        Exact model alias{" "}
        <input
          type="text"
          value={model}
          maxLength={256}
          onChange={(e) => setModel(e.target.value)}
        />
      </label>
      {capabilities?.temperature_key && (
        <label>
          Temperature (optional){" "}
          <input
            type="number"
            min="0"
            max="2"
            step="any"
            value={temperature}
            onChange={(e) => setTemperature(e.target.value)}
          />
        </label>
      )}
      {capabilities?.output_tokens_key && (
        <label>
          Response tokens (optional){" "}
          <input
            type="number"
            min="16"
            max="4096"
            value={tokens}
            onChange={(e) => setTokens(e.target.value)}
          />
        </label>
      )}
      <button
        type="button"
        disabled={!capabilities || !endpoint || !model || (!selected && !name.trim())}
        onClick={() => {
          const fields = {
            endpoint,
            provider,
            model,
            temperature: capabilities?.temperature_key && temperature ? Number(temperature) : null,
            response_tokens: capabilities?.output_tokens_key && tokens ? Number(tokens) : null,
          };
          void apply(
            selected
              ? { operation: "edit_local", id: selected.id, ...fields }
              : { operation: "create_local", name, ...fields },
          );
        }}
      >
        Save local configuration
      </button>
    </details>
  );
}
