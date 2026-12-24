import type { Section, VocalSection } from './api'

export type Piece = VocalSection
/** Where a dragged piece would land. `part`: index of the song part it lines up with. */
export type Drop = Piece & { from: Piece; part: number | null }

/** Leftovers shorter than this stay with the part next to them (a breath, an early first word). */
const CRUMB = 1.5

const partAt = (parts: Section[], t: number) => parts.findIndex((p) => p.start <= t && t < p.end)

/** A long take is offered in the pieces one wants to copy: verse by verse, chorus by chorus. */
export function piecesOf(take: Piece, parts: Section[]): Piece[] {
  const cuts = parts.map((p) => p.start).filter((t) => t > take.start + CRUMB && t < take.end - CRUMB).sort((a, b) => a - b)
  const edges = [take.start, ...cuts, take.end]
  return edges.slice(1).map((end, i) => ({ start: edges[i], end }))
}

/** The place for a piece dragged to `wanted`: the same spot in another part, else the nearest beat. */
export function placeFor(piece: Piece, wanted: number, parts: Section[], beats: number[], duration: number, reach: number): Drop {
  const home = parts[partAt(parts, (piece.start + piece.end) / 2)]
  if (home) {
    const inPart = piece.start - home.start
    let best = -1
    parts.forEach((p, i) => {
      const off = Math.abs(p.start + inPart - wanted)
      if (off < reach && (best < 0 || off < Math.abs(parts[best].start + inPart - wanted))) best = i
    })
    if (best >= 0 && parts[best].start + inPart >= 0) {
      const start = parts[best].start + inPart
      // A long chorus must not run into the verse after a shorter one.
      const spill = Math.max(0, piece.end - home.end)
      const end = Math.min(start + piece.end - piece.start, parts[best].end + spill, duration)
      return { start, end, from: { start: piece.start, end: piece.start + end - start }, part: best }
    }
  }
  let start = Math.max(0, Math.min(wanted, duration - 1))
  if (beats.length > 1) {
    const nearest = (t: number) => beats.reduce((a, b) => (Math.abs(b - t) < Math.abs(a - t) ? b : a))
    // The piece keeps its own distance from the beat, so it is sung exactly as it was.
    const moved = nearest(nearest(piece.start) + start - piece.start) - nearest(piece.start)
    if (piece.start + moved >= 0) start = piece.start + moved
  }
  const end = Math.min(start + piece.end - piece.start, duration)
  return { start, end, from: { start: piece.start, end: piece.start + end - start }, part: null }
}
