import { useEffect, useMemo, useRef } from 'react'

/** The text in large letters. While running it moves at the reader's pace; a click on a word starts from there. */
export function Prompter({ script, running, wordsPerMinute, word, onWord, locked }: {
  script: string
  running: boolean
  wordsPerMinute: number
  word: number
  onWord: (index: number) => void
  locked?: boolean
}) {
  const box = useRef<HTMLDivElement>(null)
  const speed = useRef(wordsPerMinute)
  const at = useRef(word)
  const report = useRef(onWord)
  useEffect(() => { speed.current = wordsPerMinute; report.current = onWord })

  // The words are drawn once; only the mark moves, so long texts stay smooth.
  const text = useMemo(() => script.trim().split(/\n+/).reduce<{ next: number; lines: React.ReactNode[] }>(({ next, lines }, line, i) => {
    const words = line.split(/\s+/).filter(Boolean)
    lines.push(<p key={i}>{words.map((w, k) => <span key={k} data-w={next + k}>{w} </span>)}</p>)
    return { next: next + words.length, lines }
  }, { next: 0, lines: [] }), [script])

  const mark = (index: number) => {
    const el = box.current
    const target = el?.querySelector<HTMLElement>(`[data-w="${Math.floor(index)}"]`)
    if (!el || !target) return
    el.querySelector('.now')?.classList.remove('now')
    target.classList.add('now')
    el.scrollTo({ top: target.offsetTop - el.clientHeight / 3, behavior: 'smooth' })
  }

  useEffect(() => { at.current = word; mark(word) }, [word, text])

  useEffect(() => {
    if (!running) return
    let last = performance.now()
    const t = setInterval(() => {
      const now = performance.now()
      const next = Math.min(text.next - 1, at.current + ((now - last) / 60000) * speed.current)
      last = now
      if (Math.floor(next) !== Math.floor(at.current)) mark(next)
      at.current = next
    }, 100)
    return () => {
      clearInterval(t)
      report.current(Math.floor(at.current)) // the next recording goes on from here
    }
  }, [running, text])

  return (
    <div ref={box} className="prompter" onClick={(e) => {
      const w = (e.target as HTMLElement).dataset.w
      if (!locked && w !== undefined) onWord(Number(w))
    }}>{text.lines}</div>
  )
}
