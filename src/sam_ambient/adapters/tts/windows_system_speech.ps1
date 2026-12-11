param([string]$OutputPath, [switch]$ListVoices)
$ErrorActionPreference = "Stop"
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
try { Add-Type -AssemblyName System.Speech } catch {
    [Console]::Error.WriteLine("SAM_SPEECH_RUNTIME")
    throw
}
try { $synthesizer = [System.Speech.Synthesis.SpeechSynthesizer]::new() } catch {
    [Console]::Error.WriteLine("SAM_SPEECH_INITIALIZATION")
    throw
}
try {
    if ($ListVoices) {
        $voices = @($synthesizer.GetInstalledVoices() | Where-Object Enabled | ForEach-Object {
            @{voice_id = $_.VoiceInfo.Name; locale = $_.VoiceInfo.Culture.Name; gender = $_.VoiceInfo.Gender.ToString().ToLowerInvariant()}
        })
        @{voices = $voices; default = @{voice_id = $synthesizer.Voice.Name; locale = $synthesizer.Voice.Culture.Name; gender = $synthesizer.Voice.Gender.ToString().ToLowerInvariant()}} | ConvertTo-Json -Depth 4 -Compress
        return
    }
    $format = [System.Speech.AudioFormat.SpeechAudioFormatInfo]::new(16000, 16, 1)
    $request = [Console]::In.ReadToEnd() | ConvertFrom-Json
    try { $synthesizer.SelectVoice($request.voice) } catch {
        [Console]::Error.WriteLine("SAM_SPEECH_VOICE_SELECTION")
        throw
    }
    $synthesizer.SetOutputToWaveFile($OutputPath, $format)
    $synthesizer.Speak($request.text)
} finally {
    $synthesizer.Dispose()
}
