"""Recording quality checks: decide early if a take is too poor to process."""

import numpy as np

from . import SR


def frame_rms_db(x: np.ndarray, sr: int = SR, frame_s: float = 0.02) -> np.ndarray:
    n = max(1, int(sr * frame_s))
    count = len(x) // n
    if count == 0:
        return np.array([-120.0])
    frames = x[: count * n].reshape(count, n)
    return 20 * np.log10(np.sqrt((frames ** 2).mean(axis=1)) + 1e-9)


def assess(vocal: np.ndarray, sr: int = SR, role: str = "lead") -> dict:
    """Second voices and choirs may sing only a few words, and an instrument may never pause: judged less strictly."""
    db = frame_rms_db(vocal, sr)
    noise = float(np.percentile(db, 10))
    active_mask = db > max(noise + 12, -50)
    active = float(np.percentile(db[active_mask], 70)) if active_mask.any() else noise
    clipping = float((np.abs(vocal) > 0.985).mean())
    peak_db = float(20 * np.log10(np.abs(vocal).max() + 1e-9))
    snr = active - noise
    active_ratio = float(active_mask.mean())

    problems, tips = [], []
    level = "ok"
    if active_ratio < (0.03 if role == "lead" else 0.003) or peak_db < -45:
        level = "reject"
        problems.append("לא נמצאה שירה בהקלטה, או שהיא שקטה מאוד.")
        tips.append("ודאו שבחרתם את המיקרופון הנכון ושירו קרוב יותר אליו.")
    if clipping > 0.03:
        level = "reject"
        problems.append("ההקלטה חזקה מדי ונשמעת צרומה (clipping) בחלקים גדולים.")
        tips.append("התרחקו מעט מהמיקרופון או הנמיכו את עוצמת הכניסה.")
    elif clipping > 0.002:
        level = "warning" if level == "ok" else level
        problems.append("יש רגעים שבהם ההקלטה חזקה מדי.")
        tips.append("בקטעים החזקים התרחקו מעט מהמיקרופון.")
    if role == "accompaniment":
        pass  # without pauses there is no noise floor to compare with
    elif snr < 8:
        level = "reject"
        problems.append("רעשי הרקע כמעט חזקים כמו השירה.")
        tips.append("הקליטו בחדר שקט יותר, עם דלתות וחלונות סגורים.")
    elif snr < 18:
        level = "warning" if level == "ok" else level
        problems.append("יש רעש רקע מורגש.")
        tips.append("כבו מאוורר או מזגן, והקליטו בחדר עם שטיחים ווילונות.")
    if active < -36 and level != "reject":
        level = "warning" if level == "ok" else level
        problems.append("השירה מוקלטת חלשה.")
        tips.append("התקרבו למיקרופון, למרחק של כ־15 עד 20 ס\"מ.")

    return {
        "level": level,
        "noise_floor_db": round(noise, 1),
        "vocal_level_db": round(active, 1),
        "snr_db": round(snr, 1),
        "peak_db": round(peak_db, 1),
        "clipping_ratio": round(clipping, 4),
        "problems": problems,
        "tips": tips,
    }
