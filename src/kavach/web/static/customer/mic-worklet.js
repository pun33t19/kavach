// Runs on the browser's audio thread: forwards microphone samples to the page in small blocks.
class MicCapture extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) this.port.postMessage(channel.slice(0));
    return true;
  }
}

registerProcessor("mic-capture", MicCapture);
