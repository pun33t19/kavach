// The in-app bank call: microphone in (16 kHz PCM16), Kavach's voice out (24 kHz PCM16), over
// one WebSocket to the app's voice gateway. Barge-in: when Kavach is interrupted, queued audio is
// dropped at once. Latency HUD: time from the end of the customer's speech (local silence
// detection) to the first audio from Kavach.

const OUT_RATE = 24000;
const IN_RATE = 16000;
const SEND_SAMPLES = 1600; // 100 ms at 16 kHz
const VOICE_RMS = 0.02;
const END_OF_SPEECH_MS = 700;

export class MicUnavailable extends Error {
  constructor(reason, cause) {
    super(`microphone ${reason}`);
    this.reason = reason; // "busy" | "denied" | "unsupported"
    this.cause = cause;
  }
}

function micReason(error) {
  if (!error) return "unsupported";
  if (error.name === "NotAllowedError" || error.name === "SecurityError") return "denied";
  if (error.name === "NotReadableError" || error.name === "AbortError") return "busy";
  return "unsupported";
}

function downsample(input, fromRate) {
  const ratio = fromRate / IN_RATE;
  const out = new Int16Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    const v = Math.max(-1, Math.min(1, sum / Math.max(1, end - start)));
    out[i] = v < 0 ? v * 0x8000 : v * 0x7fff;
  }
  return out;
}

export function createAudio() {
  // Call this synchronously inside the Answer tap: iPhones only start audio from a gesture.
  const ctx = new AudioContext();
  ctx.resume();
  return ctx;
}

export async function startVoiceCall(callId, on, ctx) {
  if (!navigator.mediaDevices?.getUserMedia) {
    await ctx.close();
    throw new MicUnavailable("unsupported");
  }
  await ctx.resume();
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (error) {
    await ctx.close();
    throw new MicUnavailable(micReason(error), error);
  }
  if (on.isCancelled?.()) {
    // The customer switched to tapping while the microphone prompt was open: never connect.
    stream.getTracks().forEach((t) => t.stop());
    await ctx.close();
    throw new MicUnavailable("cancelled");
  }

  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}/api/voice/${encodeURIComponent(callId)}`);
  ws.binaryType = "arraybuffer";

  // --- playback --------------------------------------------------------------------------------
  let playHead = 0;
  const playing = new Set();
  function play(buffer) {
    const pcm = new Int16Array(buffer);
    const audio = ctx.createBuffer(1, pcm.length, OUT_RATE);
    const channel = audio.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 0x8000;
    const source = ctx.createBufferSource();
    source.buffer = audio;
    source.connect(ctx.destination);
    playHead = Math.max(playHead, ctx.currentTime);
    source.start(playHead);
    playHead += audio.duration;
    playing.add(source);
    source.onended = () => playing.delete(source);
  }
  function stopPlayback() {
    for (const source of playing) {
      try {
        source.stop();
      } catch {
        /* already stopped */
      }
    }
    playing.clear();
    playHead = ctx.currentTime;
  }

  // --- capture, silence detection and latency --------------------------------------------------
  await ctx.audioWorklet.addModule("/customer/mic-worklet.js");
  const source = ctx.createMediaStreamSource(stream);
  const capture = new AudioWorkletNode(ctx, "mic-capture");
  const mute = ctx.createGain();
  mute.gain.value = 0; // keep the worklet running without playing the microphone back
  source.connect(capture).connect(mute).connect(ctx.destination);

  let pending = new Int16Array(0);
  let lastVoiceAt = 0;
  let speaking = false;
  let endOfSpeechAt = 0;
  let measured = true;
  capture.port.onmessage = (event) => {
    const samples = event.data;
    let energy = 0;
    for (const s of samples) energy += s * s;
    const now = performance.now();
    if (Math.sqrt(energy / samples.length) > VOICE_RMS) {
      lastVoiceAt = now;
      speaking = true;
    } else if (speaking && now - lastVoiceAt > END_OF_SPEECH_MS) {
      speaking = false;
      endOfSpeechAt = lastVoiceAt;
      measured = false;
    }
    const chunk = downsample(samples, ctx.sampleRate);
    const merged = new Int16Array(pending.length + chunk.length);
    merged.set(pending);
    merged.set(chunk, pending.length);
    pending = merged;
    while (pending.length >= SEND_SAMPLES && ws.readyState === WebSocket.OPEN) {
      ws.send(pending.slice(0, SEND_SAMPLES).buffer);
      pending = pending.slice(SEND_SAMPLES);
    }
  };

  ws.onmessage = (event) => {
    if (event.data instanceof ArrayBuffer) {
      if (!measured && endOfSpeechAt) {
        const ms = Math.round(performance.now() - endOfSpeechAt);
        measured = true;
        on.latency?.(ms);
        ws.send(JSON.stringify({ type: "latency", ms }));
      }
      play(event.data);
      return;
    }
    const data = JSON.parse(event.data);
    if (data.type === "interrupted") stopPlayback();
    on.message?.(data);
  };

  let finished = false;
  async function finish() {
    if (finished) return;
    finished = true;
    stream.getTracks().forEach((t) => t.stop());
    capture.port.onmessage = null;
    // Let Kavach's last words finish playing before closing the audio output.
    const remaining = Math.max(0, playHead - ctx.currentTime);
    setTimeout(() => ctx.close().catch(() => {}), remaining * 1000 + 200);
  }
  ws.onclose = () => {
    finish();
    on.closed?.();
  };
  ws.onerror = () => on.error?.("The call could not connect.");

  return {
    hangUp() {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "hangup" }));
      stopPlayback();
      finish();
    },
  };
}
