// The in-app bank call: microphone in (16 kHz PCM16), Kavach's voice out (24 kHz PCM16), over
// one WebSocket to the app's voice gateway. Barge-in: when Kavach is interrupted, queued audio is
// dropped at once. Latency HUD: time from the end of the customer's speech (local silence
// detection) to the first audio from Kavach.

const OUT_RATE = 24000;
const IN_RATE = 16000;
const SEND_SAMPLES = 1600; // 100 ms at 16 kHz
const VOICE_RMS = 0.02;
// While Kavach is speaking, only clearly louder sound counts as the customer talking over it. Quieter
// sound is Kavach's own voice leaking back from the loudspeaker (or room noise): sending it would make
// Gemini think it was interrupted and cut the end of its sentence.
const BARGE_IN_RMS = 0.08;
const END_OF_SPEECH_MS = 700;
const TURN_FADE_S = 0.06; // taper the last 60 ms of each turn instead of stopping at full volume
const INTERRUPT_FADE_S = 0.04;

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

// `path` lets the branch counter use the same call over the staff socket (ticket #7).
export async function startVoiceCall(callId, on, ctx, path = `/api/voice/${encodeURIComponent(callId)}`) {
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

  // Load the microphone module before opening the socket: no await may sit between opening the
  // socket and attaching its handlers, or the first messages ("started", Kavach's first words) are lost.
  await ctx.audioWorklet.addModule("/customer/mic-worklet.js");
  if (on.isCancelled?.()) {
    // Switched to tapping while the module loaded: still never connect.
    stream.getTracks().forEach((t) => t.stop());
    await ctx.close();
    throw new MicUnavailable("cancelled");
  }
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}${path}`);
  ws.binaryType = "arraybuffer";
  // Switched to tapping while the socket connected: close it before the server starts a check.
  ws.addEventListener("open", () => {
    if (on.isCancelled?.()) ws.close();
  });

  // --- playback --------------------------------------------------------------------------------
  const output = ctx.createGain(); // one volume control for Kavach's voice, used for the fades
  // "Louder" on the call screen. A web page cannot switch between earpiece and loudspeaker, so the
  // honest control is volume: this boost sits after the fades and before the speaker.
  const boost = ctx.createGain();
  output.connect(boost).connect(ctx.destination);
  // Reads how loud Kavach is right now, for the voice visual. Listening only: it plays nothing.
  const outLevel = ctx.createAnalyser();
  outLevel.fftSize = 1024;
  output.connect(outLevel);
  const outSamples = new Float32Array(outLevel.fftSize);
  let playHead = 0;
  const playing = new Set();
  const isSpeaking = () => ctx.currentTime < playHead;
  function play(buffer) {
    const pcm = new Int16Array(buffer);
    const audio = ctx.createBuffer(1, pcm.length, OUT_RATE);
    const channel = audio.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 0x8000;
    const source = ctx.createBufferSource();
    source.buffer = audio;
    source.connect(output);
    playHead = Math.max(playHead, ctx.currentTime);
    source.start(playHead);
    playHead += audio.duration;
    playing.add(source);
    source.onended = () => playing.delete(source);
  }
  function fadeOutTurn() {
    // End of Kavach's turn: ramp the last few milliseconds down, then restore the volume.
    if (!isSpeaking()) return;
    const gain = output.gain;
    const start = Math.max(ctx.currentTime, playHead - TURN_FADE_S);
    gain.cancelScheduledValues(ctx.currentTime);
    gain.setValueAtTime(1, start);
    gain.linearRampToValueAtTime(0.0001, playHead);
    gain.setValueAtTime(1, playHead + 0.01);
    playHead += 0.01; // the next turn starts after the volume is restored
  }
  function stopPlayback() {
    // A real interruption: fade out quickly instead of cutting mid-sound, then drop the queue.
    const now = ctx.currentTime;
    const gain = output.gain;
    gain.cancelScheduledValues(now);
    gain.setValueAtTime(gain.value, now);
    gain.linearRampToValueAtTime(0.0001, now + INTERRUPT_FADE_S);
    gain.setValueAtTime(1, now + INTERRUPT_FADE_S + 0.01);
    for (const source of playing) {
      try {
        source.stop(now + INTERRUPT_FADE_S);
      } catch {
        /* already stopped */
      }
    }
    playing.clear();
    playHead = now + INTERRUPT_FADE_S + 0.01;
  }

  // --- capture, silence detection and latency --------------------------------------------------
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
  let micLevel = 0; // the customer's loudness, after the echo gate, for the voice visual
  let muted = false; // the Mute button: Kavach hears silence, exactly like a muted phone call
  capture.port.onmessage = (event) => {
    let samples = event.data;
    let energy = 0;
    for (const s of samples) energy += s * s;
    let rms = Math.sqrt(energy / samples.length);
    if (muted) {
      samples = new Float32Array(samples.length);
      rms = 0;
    }
    const now = performance.now();
    const kavachSpeaking = isSpeaking();
    micLevel = kavachSpeaking && rms < BARGE_IN_RMS ? 0 : rms;
    // Echo gate: while Kavach speaks, send silence unless the customer is clearly talking over it.
    if (kavachSpeaking && rms < BARGE_IN_RMS) samples = new Float32Array(samples.length);
    if (rms > (kavachSpeaking ? BARGE_IN_RMS : VOICE_RMS)) {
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
    if (data.type === "turn_complete") fadeOutTurn();
    on.message?.(data);
  };

  let finished = false;
  async function finish() {
    if (finished) return;
    finished = true;
    stream.getTracks().forEach((t) => t.stop());
    capture.port.onmessage = null;
    micLevel = 0;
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
    // Loudness (RMS, 0 to about 0.5) of Kavach's voice and the customer's microphone, for the visual.
    levels() {
      if (ctx.state === "closed") return { kavach: 0, customer: 0 };
      outLevel.getFloatTimeDomainData(outSamples);
      let energy = 0;
      for (const s of outSamples) energy += s * s;
      return { kavach: Math.sqrt(energy / outSamples.length), customer: micLevel };
    },
    setMuted(flag) {
      muted = Boolean(flag);
    },
    setLouder(flag) {
      if (ctx.state !== "closed") boost.gain.setTargetAtTime(flag ? 1.6 : 1, ctx.currentTime, 0.05);
    },
    hangUp() {
      if (ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify({ type: "hangup" }));
      // Close even while still connecting, so no check runs on after the customer hung up.
      if (ws.readyState !== WebSocket.CLOSED) ws.close();
      stopPlayback();
      finish();
    },
  };
}
