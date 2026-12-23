let shared: AudioContext | null = null

export function audioContext(): AudioContext {
  if (!shared || shared.state === 'closed') shared = new AudioContext({ latencyHint: 'interactive' })
  if (shared.state === 'suspended') void shared.resume()
  return shared
}

export async function decode(bytes: ArrayBuffer): Promise<AudioBuffer> {
  return audioContext().decodeAudioData(bytes.slice(0))
}

export const toDb = (v: number) => (v > 0 ? 20 * Math.log10(v) : -120)

/** 16-bit mono WAV. Internal work is WAV, as decided in the spec. */
export function encodeWav(samples: Float32Array, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2)
  const v = new DataView(buffer)
  const str = (o: number, s: string) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)))
  str(0, 'RIFF'); v.setUint32(4, 36 + samples.length * 2, true); str(8, 'WAVE')
  str(12, 'fmt '); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true)
  v.setUint32(24, sampleRate, true); v.setUint32(28, sampleRate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true)
  str(36, 'data'); v.setUint32(40, samples.length * 2, true)
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]))
    v.setInt16(44 + i * 2, s < 0 ? s * 0x8000 : s * 0x7fff, true)
  }
  return new Blob([buffer], { type: 'application/octet-stream' })
}

/** Peak envelope for drawing waveforms. */
export function peaks(buffer: AudioBuffer, count: number): Float32Array {
  const data = buffer.getChannelData(0)
  const out = new Float32Array(count)
  const step = Math.max(1, Math.floor(data.length / count))
  for (let i = 0; i < count; i++) {
    let max = 0
    for (let j = i * step, end = Math.min(data.length, j + step); j < end; j += 4) {
      const a = Math.abs(data[j])
      if (a > max) max = a
    }
    out[i] = max
  }
  return out
}

// ---------- microphone ----------

const WORKLET = `
class Capture extends AudioWorkletProcessor {
  constructor() {
    super(); this.on = false; this.buf = []; this.size = 0
    this.port.onmessage = (e) => {
      if (e.data === 'start') { this.on = true; this.port.postMessage({ started: currentFrame }) }
      if (e.data === 'stop') { this.flush(); this.on = false; this.port.postMessage({ stopped: true }) }
    }
  }
  flush() { if (this.size) { const out = new Float32Array(this.size); let o = 0; for (const b of this.buf) { out.set(b, o); o += b.length } this.port.postMessage({ chunk: out }, [out.buffer]); this.buf = []; this.size = 0 } }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0]
    if (ch) {
      let peak = 0, sum = 0
      for (let i = 0; i < ch.length; i++) { const a = Math.abs(ch[i]); if (a > peak) peak = a; sum += ch[i] * ch[i] }
      this.port.postMessage({ level: { peak, rms: Math.sqrt(sum / ch.length) } })
      if (this.on) { this.buf.push(new Float32Array(ch)); this.size += ch.length; if (this.size >= 8192) this.flush() }
    }
    return true
  }
}
registerProcessor('singlab-capture', Capture)
`

let workletLoaded: Promise<void> | null = null

export type Level = { peak: number; rms: number }

export class Microphone {
  stream!: MediaStream
  node!: AudioWorkletNode
  private source!: MediaStreamAudioSourceNode
  private chunks: Float32Array[] = []
  private startFrame = 0
  private stopResolve: (() => void) | null = null
  onLevel: (l: Level) => void = () => {}

  static async open(deviceId?: string): Promise<Microphone> {
    const ctx = audioContext()
    if (!workletLoaded) {
      const url = URL.createObjectURL(new Blob([WORKLET], { type: 'text/javascript' }))
      workletLoaded = ctx.audioWorklet.addModule(url)
    }
    await workletLoaded
    const mic = new Microphone()
    // Raw signal: browser "enhancements" smear the voice and break timing measurement.
    mic.stream = await navigator.mediaDevices.getUserMedia({
      audio: {
        deviceId: deviceId ? { exact: deviceId } : undefined,
        echoCancellation: false,
        noiseSuppression: false,
        autoGainControl: false,
        channelCount: 1,
      },
    })
    mic.source = ctx.createMediaStreamSource(mic.stream)
    mic.node = new AudioWorkletNode(ctx, 'singlab-capture', { numberOfInputs: 1, numberOfOutputs: 1 })
    // Keep the node in the rendered graph (silently) so every browser keeps pulling audio through it.
    const mute = ctx.createGain()
    mute.gain.value = 0
    mic.node.connect(mute).connect(ctx.destination)
    let smoothed = 0
    mic.node.port.onmessage = (e) => {
      const d = e.data
      if (d.level) {
        smoothed = Math.max(d.level.rms, smoothed * 0.9)
        mic.onLevel({ peak: d.level.peak, rms: smoothed })
      } else if (d.chunk) mic.chunks.push(d.chunk)
      else if (d.started !== undefined) mic.startFrame = d.started
      else if (d.stopped) mic.stopResolve?.()
    }
    mic.source.connect(mic.node)
    return mic
  }

  /** Input latency reported by the browser (seconds), when available. */
  get inputLatency(): number {
    const s = this.stream.getAudioTracks()[0]?.getSettings() as MediaTrackSettings & { latency?: number }
    return typeof s?.latency === 'number' ? s.latency : 0.01
  }

  start(): Promise<number> {
    this.chunks = []
    return new Promise((resolve) => {
      const prev = this.node.port.onmessage
      this.node.port.onmessage = (e) => {
        prev?.call(this.node.port, e)
        if (e.data.started !== undefined) {
          this.node.port.onmessage = prev
          resolve(e.data.started / audioContext().sampleRate)
        }
      }
      this.node.port.postMessage('start')
    })
  }

  /** Context time (s) at which the first recorded sample was captured. */
  get startTime(): number {
    return this.startFrame / audioContext().sampleRate
  }

  async stop(): Promise<Float32Array> {
    await new Promise<void>((resolve) => {
      this.stopResolve = resolve
      this.node.port.postMessage('stop')
    })
    const total = this.chunks.reduce((n, c) => n + c.length, 0)
    const out = new Float32Array(total)
    let o = 0
    for (const c of this.chunks) { out.set(c, o); o += c.length }
    this.chunks = []
    return out
  }

  close(): void {
    try { this.source.disconnect(); this.node.disconnect() } catch { /* already closed */ }
    this.stream.getTracks().forEach((t) => t.stop())
  }
}

export async function listMicrophones(): Promise<MediaDeviceInfo[]> {
  const all = await navigator.mediaDevices.enumerateDevices()
  return all.filter((d) => d.kind === 'audioinput')
}

// ---------- playback ----------

/** Plays several buffers in sync; each layer has its own gain so we can switch before/after instantly. */
export class MultiPlayer {
  private ctx = audioContext()
  private sources: AudioBufferSourceNode[] = []
  private gains: GainNode[]
  private startedAt = 0
  private offset = 0
  playing = false
  readonly duration: number
  onEnded: () => void = () => {}

  private buffers: AudioBuffer[]

  constructor(buffers: AudioBuffer[], levels: number[]) {
    this.buffers = buffers
    this.gains = buffers.map((_, i) => {
      const g = this.ctx.createGain()
      g.gain.value = levels[i] ?? 1
      g.connect(this.ctx.destination)
      return g
    })
    this.duration = Math.max(...buffers.map((b) => b.duration))
  }

  get position(): number {
    return this.playing ? Math.min(this.duration, this.offset + this.ctx.currentTime - this.startedAt) : this.offset
  }

  play(from = this.position): void {
    this.stopSources()
    if (this.ctx.state === 'suspended') void this.ctx.resume()
    this.offset = from >= this.duration ? 0 : from
    const when = this.ctx.currentTime + 0.03
    this.sources = this.buffers.map((b, i) => {
      const s = this.ctx.createBufferSource()
      s.buffer = b
      s.connect(this.gains[i])
      s.start(when, Math.min(this.offset, b.duration))
      return s
    })
    this.sources[0].onended = () => {
      if (this.playing && this.position >= this.duration - 0.05) {
        this.playing = false
        this.offset = 0
        this.onEnded()
      }
    }
    this.startedAt = when
    this.playing = true
  }

  pause(): void {
    this.offset = this.position
    this.playing = false
    this.stopSources()
  }

  seek(t: number): void {
    if (this.playing) this.play(t)
    else this.offset = t
  }

  setLevel(index: number, value: number, fade = 0.04): void {
    const g = this.gains[index]
    if (!g) return
    g.gain.cancelScheduledValues(this.ctx.currentTime)
    g.gain.setTargetAtTime(value, this.ctx.currentTime, fade)
  }

  private stopSources(): void {
    for (const s of this.sources) {
      s.onended = null
      try { s.stop() } catch { /* not started */ }
      s.disconnect()
    }
    this.sources = []
  }

  dispose(): void {
    this.playing = false
    this.stopSources()
    this.gains.forEach((g) => g.disconnect())
  }
}

/**
 * Preview of a rearranged song, built in the browser exactly like the server renders it:
 * each part rings on for a short overlap into the next one (equal-power crossfade).
 */
export function arrangeBuffer(buffer: AudioBuffer, sections: { start: number; end: number }[], order: number[], fadeSeconds = 0.03): AudioBuffer {
  const rate = buffer.sampleRate
  const fade = Math.round(fadeSeconds * rate)
  const pieces = order.map((i) => {
    const a = Math.round(sections[i].start * rate)
    return [a, Math.round(sections[i].end * rate) - a]
  })
  const total = Math.max(1, pieces.reduce((n, [, len]) => n + len, 0) + fade)
  const out = audioContext().createBuffer(buffer.numberOfChannels, total, rate)
  for (let ch = 0; ch < buffer.numberOfChannels; ch++) {
    const src = buffer.getChannelData(ch)
    const dst = out.getChannelData(ch)
    let at = 0
    pieces.forEach(([a, len], k) => {
      const n = Math.min(len + fade, src.length - a, total - at)
      for (let j = 0; j < n; j++) {
        let v = src[a + j]
        if (k > 0 && j < fade) v *= Math.sin((j / fade) * (Math.PI / 2)) ** 2
        if (j >= len) v *= Math.cos(((j - len) / fade) * (Math.PI / 2)) ** 2
        dst[at + j] += v
      }
      at += len
    })
  }
  return out
}

// ---------- channels: takes placed on the song's timeline ----------

/** Plays `buffer` from `offset` between two song positions (all in seconds). */
export type Segment = { buffer: AudioBuffer; start: number; end: number; offset: number }
/** `envelope`: [song position, gain] points joined by straight lines (fades, stepping back under speech). */
export type Layer = { id: string; level: number; pan?: number; segments: Segment[]; envelope?: [number, number][] }

/** Height of a line drawn through the points. */
export function envelopeAt(points: [number, number][], t: number): number {
  const next = points.findIndex(([x]) => x > t)
  if (next === 0) return points[0][1]
  if (next < 0) return points[points.length - 1][1]
  const [[x0, y0], [x1, y1]] = [points[next - 1], points[next]]
  return y0 + ((t - x0) / (x1 - x0)) * (y1 - y0)
}

/** Typical loudness of the speech (or music) in a recording, without its silences. */
export function activeLevel(buffer: AudioBuffer): number {
  const data = buffer.getChannelData(0)
  const step = Math.round(buffer.sampleRate * 0.05)
  const frames: number[] = []
  for (let i = 0; i + step <= data.length; i += step) {
    let sum = 0
    for (let j = i; j < i + step; j += 4) sum += data[j] * data[j]
    frames.push(Math.sqrt(sum / (step / 4)))
  }
  frames.sort((a, b) => a - b)
  return frames[Math.floor(frames.length * 0.8)] ?? 0
}

/** The segments without what falls inside start..end. */
export function cutRange(segments: Segment[], start: number, end: number): Segment[] {
  return segments.flatMap((s) => {
    if (s.end <= start || s.start >= end) return [s]
    const left = s.start < start ? [{ ...s, end: start }] : []
    const right = s.end > end ? [{ ...s, start: end, offset: s.offset + end - s.start }] : []
    return [...left, ...right]
  })
}

/** Takes from oldest to newest: where they overlap only the newest is heard, as in the server's mix. */
export const joinTakes = (takes: Segment[]) =>
  takes.reduce<Segment[]>((heard, take) => [...cutRange(heard, take.start, take.end), take], [])

/** Plays all channels in sync, from any position to any position. */
export class SongPlayer {
  private ctx = audioContext()
  private strips = new Map<string, { gain: GainNode; pan: StereoPannerNode; shape: GainNode }>()
  private sources: AudioScheduledSourceNode[] = []
  private startedAt = 0
  private from = 0
  private to = 0
  playing = false
  onEnded: () => void = () => {}

  get position(): number {
    return this.playing ? Math.min(this.to, Math.max(this.from, this.from + this.ctx.currentTime - this.startedAt)) : this.from
  }

  /** Returns the audio-clock time at which `from` is played. */
  play(layers: Layer[], from: number, to: number, delay = 0.05): number {
    this.stop()
    const when = this.ctx.currentTime + delay
    for (const layer of layers) {
      const gain = this.ctx.createGain()
      const pan = this.ctx.createStereoPanner()
      gain.gain.value = layer.level
      pan.pan.value = layer.pan ?? 0
      const shape = this.ctx.createGain()
      if (layer.envelope?.length) {
        shape.gain.setValueAtTime(envelopeAt(layer.envelope, from), when)
        for (const [t, value] of layer.envelope) if (t > from) shape.gain.linearRampToValueAtTime(value, when + t - from)
      }
      shape.connect(gain).connect(pan).connect(this.ctx.destination)
      this.strips.set(layer.id, { gain, pan, shape })
      for (const s of layer.segments) {
        const a = Math.max(from, s.start)
        const b = Math.min(to, s.end)
        const offset = s.offset + a - s.start
        if (b <= a || offset + (b - a) <= 0) continue
        const early = Math.max(0, -offset) // the take began after its place in the song
        const source = this.ctx.createBufferSource()
        source.buffer = s.buffer
        source.connect(shape)
        source.start(when + a - from + early, offset + early, b - a - early)
        this.sources.push(source)
      }
    }
    const clock = this.ctx.createConstantSource() // silent: tells exactly when `to` is reached
    const mute = this.ctx.createGain()
    mute.gain.value = 0
    clock.connect(mute).connect(this.ctx.destination)
    clock.onended = () => {
      if (!this.playing) return
      this.stop()
      this.from = to
      this.onEnded()
    }
    clock.start(when)
    clock.stop(when + Math.max(0.01, to - from))
    this.sources.push(clock)
    this.startedAt = when
    this.from = from
    this.to = to
    this.playing = true
    return when
  }

  setLevel(id: string, level: number, pan?: number): void {
    const strip = this.strips.get(id)
    strip?.gain.gain.setTargetAtTime(level, this.ctx.currentTime, 0.03)
    if (pan !== undefined) strip?.pan.pan.setTargetAtTime(pan, this.ctx.currentTime, 0.03)
  }

  stop(): void {
    this.from = this.position
    this.playing = false
    for (const s of this.sources) {
      s.onended = null
      try { s.stop() } catch { /* not started */ }
      s.disconnect()
    }
    this.sources = []
    this.strips.forEach(({ gain, pan, shape }) => { shape.disconnect(); gain.disconnect(); pan.disconnect() })
    this.strips.clear()
  }
}
