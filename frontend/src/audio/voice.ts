/** Pitch of a sung note (MIDI number, with fraction), or null for silence and noise. McLeod's method. */
export function sungNote(samples: Float32Array, sampleRate: number): number | null {
  // Half the sample rate is plenty for a voice, and four times faster.
  const rate = sampleRate / 2
  const x = new Float32Array(samples.length >> 1)
  for (let i = 0; i < x.length; i++) x[i] = (samples[2 * i] + samples[2 * i + 1]) / 2
  let energy = 0
  for (const v of x) energy += v * v
  if (Math.sqrt(energy / x.length) < 0.006) return null
  const half = x.length >> 1
  const longest = Math.min(half, Math.floor(rate / 65))
  const nsdf = new Float32Array(longest + 1)
  for (let lag = 0; lag <= longest; lag++) {
    let match = 0
    let power = 0
    for (let i = 0; i < half; i++) {
      match += x[i] * x[i + lag]
      power += x[i] * x[i] + x[i + lag] * x[i + lag]
    }
    nsdf[lag] = (2 * match) / (power + 1e-12)
  }
  // The highest point of every hump after the first dip; the first one that is nearly the best is the pitch.
  const tops: number[] = []
  let lag = 1
  while (lag < longest && nsdf[lag] > 0) lag++
  while (lag < longest) {
    while (lag < longest && nsdf[lag] <= 0) lag++
    let top = lag
    while (lag < longest && nsdf[lag] > 0) {
      if (nsdf[lag] > nsdf[top]) top = lag
      lag++
    }
    if (top > 1 && top < longest) tops.push(top)
  }
  if (!tops.length) return null
  const best = Math.max(...tops.map((t) => nsdf[t]))
  if (best < 0.8) return null
  const t = tops.find((k) => nsdf[k] > 0.9 * best)!
  const [a, b, c] = [nsdf[t - 1], nsdf[t], nsdf[t + 1]]
  const exact = t + (0.5 * (a - c)) / (a - 2 * b + c || 1)
  const f = rate / exact
  return f > 1100 ? null : 69 + 12 * Math.log2(f / 440)
}

export type VoiceRange = { low: number; high: number }

/** How badly a melody fits a singer: semitones outside the comfortable range; too high hurts more than too low. */
const strain = (melody: VoiceRange, voice: VoiceRange, by: number) =>
  1.5 * Math.max(0, melody.high + by - voice.high) + Math.max(0, voice.low - melody.low - by)

/**
 * The key change (semitones) that puts the melody in the singer's range. A singer may also take the whole song an
 * octave lower or higher than the original, as men and women do, so only the remainder needs a new key.
 */
export function bestShift(melody: VoiceRange, voice: VoiceRange, limit = 6): { shift: number; octave: -1 | 0 | 1; strain: number } {
  let best = { shift: 0, octave: 0 as -1 | 0 | 1, strain: Infinity }
  let score = Infinity
  for (const octave of [0, -1, 1] as const)
    for (let shift = -limit; shift <= limit; shift++) {
      const bad = strain(melody, voice, shift + 12 * octave)
      // Inside the range: prefer the middle of the voice, but not at the price of a far key.
      const centre = Math.abs((melody.low + melody.high) / 2 + shift + 12 * octave - (voice.low + voice.high) / 2)
      const total = bad * 10 + Math.abs(shift) * 0.6 + centre * 0.4 + Math.abs(octave)
      if (total < score) { score = total; best = { shift, octave, strain: bad } }
    }
  return best
}

const NAMES = ['דו', 'דו דיאז', 'רה', 'מי במול', 'מי', 'פה', 'פה דיאז', 'סול', 'לה במול', 'לה', 'סי במול', 'סי']
export const noteName = (midi: number) => NAMES[((Math.round(midi) % 12) + 12) % 12]

const RANGE_KEY = 'singlab-voice-range'

/** The singer's comfortable range, kept only in this browser. */
export function savedRange(): VoiceRange | null {
  try {
    const r = JSON.parse(localStorage.getItem(RANGE_KEY) ?? 'null')
    return r && r.high - r.low >= 5 ? r : null
  } catch {
    return null
  }
}

export function saveRange(r: VoiceRange): void {
  try { localStorage.setItem(RANGE_KEY, JSON.stringify(r)) } catch { /* private window: kept for this visit only */ }
  window.dispatchEvent(new CustomEvent('singlab-range', { detail: r }))
}
