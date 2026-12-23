import type { Cue, Narration } from './api'

/** The characters a voice can have. The keys are those of the server (dsp/narration.py). */
export const VOICES = [
  { key: 'natural', name: 'טבעי', hint: 'הקול שלכם, נקי וברור. מתאים לכל דבר.' },
  { key: 'story', name: 'מספר סיפורים', hint: 'חם וקרוב, כמו מי שיושב לידכם ומספר.' },
  { key: 'radio', name: 'קריין רדיו', hint: 'עמוק, מלא ובעוצמה אחידה.' },
  { key: 'bright', name: 'הודעה ופרסום', hint: 'בהיר ואנרגטי, בולט גם מעל מוזיקה.' },
  { key: 'deep', name: 'ענק', hint: 'נמוך וגדול. לדמות של ענק, דוב או מלך.' },
  { key: 'young', name: 'דמות קטנה', hint: 'גבוה ודק. לדמות של ילד, ציפור או גמד.' },
  { key: 'robot', name: 'רובוט', hint: 'קול מכני שכולו בצליל אחד.' },
  { key: 'phone', name: 'טלפון', hint: 'כאילו הדובר נמצא בצד השני של הקו.' },
  { key: 'oldradio', name: 'רדיו ישן', hint: 'צליל של הקלטה מלפני שנים רבות.' },
  { key: 'hall', name: 'אולם גדול', hint: 'הד של אולם. לנאום או לרגע חגיגי.' },
  { key: 'thoughts', name: 'מחשבות', hint: 'קול מרחף, לזיכרון או למה שהדמות חושבת.' },
  { key: 'far', name: 'מרחוק', hint: 'חלש ומהדהד, כמו קריאה מעבר להר.' },
]

export const CATEGORIES = [
  { key: 'music', name: 'מוזיקת רקע', hint: 'חוזרת על עצמה לאורך כל הקריינות, ונחלשת כשמדברים.' },
  { key: 'voices', name: 'קולות בלי כלים', hint: 'רקע של קולות בלבד, בלי כלי נגינה.' },
  { key: 'ambience', name: 'אווירה', hint: 'מכניסה את המאזין למקום: יער, ים, לילה.' },
  { key: 'effects', name: 'אפקטים', hint: 'צליל קצר, שנכנס במקום המסומן על ציר הזמן.' },
  { key: 'own', name: 'הצלילים שלי', hint: 'מוזיקה או צליל מהמחשב. יש להשתמש רק בקבצים שמותר לכם.' },
]

type PresetCue = Partial<Omit<Cue, 'id' | 'start'>> & { sound: string; at: 'start' | 'end' }
export type Preset = { name: string; hint: string; voice: string; loudness: Narration['loudness']; cues: PresetCue[] }

const bed = (sound: string, volume = 1): PresetCue => ({ sound, at: 'start', volume, fade_in: 1.5, fade_out: 3 })

export const PRESETS: Preset[] = [
  { name: 'סיפור לילדים', hint: 'קול חם, מוזיקה קסומה וצלצול בסוף', voice: 'story', loudness: 'podcast', cues: [bed('story'), { sound: 'ding', at: 'end', duck: false }] },
  { name: 'סיפור לפני השינה', hint: 'רגוע, עם לילה וצרצרים ברקע', voice: 'story', loudness: 'calm', cues: [bed('calm', 0.8), bed('night', 0.6)] },
  { name: 'פודקאסט', hint: 'קול רדיו, מוזיקה קלילה בפתיחה ובסיום', voice: 'radio', loudness: 'podcast', cues: [{ sound: 'podcast', at: 'start', length: 12, fade_out: 5 }, { sound: 'podcast', at: 'end', length: 10, fade_in: 1, fade_out: 5 }] },
  { name: 'שיעור ודברי תורה', hint: 'קול נקי וברור, בלי רקע', voice: 'natural', loudness: 'podcast', cues: [] },
  { name: 'סיפור בלי כלי נגינה', hint: 'מקהלה רכה של קולות בלבד', voice: 'story', loudness: 'podcast', cues: [bed('choir')] },
  { name: 'סיפור מתח', hint: 'רקע מתוח, רוח ומכה עמוקה בסוף', voice: 'radio', loudness: 'podcast', cues: [bed('tension'), bed('wind', 0.7), { sound: 'boom', at: 'end', duck: false }] },
  { name: 'הודעה או הזמנה', hint: 'צלצול, קול בהיר ומוזיקה מרוממת', voice: 'bright', loudness: 'loud', cues: [{ sound: 'ding', at: 'start', duck: false, volume: 0.7 }, bed('hope')] },
]
