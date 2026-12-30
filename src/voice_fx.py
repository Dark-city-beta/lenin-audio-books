"""Эффекты голосов типажей WH40k поверх готовой реплики (48 кГц). Код перенесён без изменений из лаборатории
(/mnt/city17/voice_lab/types/fx.py, 12.12.2026): цепочки, принятые владельцем проекта на странице «типажи 3»:
демон (demonl1, лёгкий, поверх голоса Qwen), техножрец (magos3b), псайкер (psy3b), титан (titan3b, рация),
некрон (nec3b). Громкость речи после эффекта подгоняется к сухому звуку, пики мягко ограничиваются (finish).
Нужны praat-parselmouth и pyworld (поставлены в окружение комплекса 12.12.2026)."""
import numpy as np
import scipy.signal as ss
import parselmouth
import pyworld as pw
from parselmouth.praat import call

SR = 48000
RNG = np.random.default_rng(17)


def sos_filter(x, kind, f, order=4):
    return ss.sosfilt(ss.butter(order, f, kind, fs=SR, output="sos"), x)

def bp(x, lo, hi): return sos_filter(x, "bandpass", [lo, hi])

def lp(x, f): return sos_filter(x, "lowpass", f, 2)

def biquad(x, kind, f0, gain_db, q=0.9):
    """RBJ: peaking и полки."""
    A = 10 ** (gain_db / 40); w = 2 * np.pi * f0 / SR; cw, sw = np.cos(w), np.sin(w); al = sw / (2 * q)
    if kind == "peak":
        b = [1 + al * A, -2 * cw, 1 - al * A]; a = [1 + al / A, -2 * cw, 1 - al / A]
    else:
        sq = 2 * np.sqrt(A) * al; s = 1 if kind == "high" else -1
        b = [A * ((A + 1) + s * (A - 1) * cw + sq), -2 * s * A * ((A - 1) + s * (A + 1) * cw), A * ((A + 1) + s * (A - 1) * cw - sq)]
        a = [(A + 1) - s * (A - 1) * cw + sq, 2 * s * ((A - 1) - s * (A + 1) * cw), (A + 1) - s * (A - 1) * cw - sq]
    return ss.lfilter(np.array(b) / a[0], np.array(a) / a[0], x)

def sat(x, drive):
    pk = np.max(np.abs(x)) or 1.0
    return np.tanh(drive * x / pk) / np.tanh(drive) * pk

def comb(x, ms, fb, mix):
    d = max(1, int(SR * ms / 1000)); a = np.zeros(d + 1); a[0] = 1; a[d] = -fb
    return (1 - mix) * x + mix * ss.lfilter([1.0], a, x) * (1 - fb)

def ring(x, f, mix):
    t = np.arange(len(x)) / SR
    return (1 - mix) * x + mix * x * np.sin(2 * np.pi * f * t)

def crush(x, bits, sr_down):
    step = SR / sr_down; idx = (np.floor(np.arange(len(x)) / step) * step).astype(int)
    y = x[np.minimum(idx, len(x) - 1)]; q = 2 ** (bits - 1)
    return np.round(y * q) / q

def reverb(x, rt60, wet, pre_ms=20, damp=6000, seed=1):
    n = int(SR * min(rt60 * 1.2, 6)); t = np.arange(n) / SR
    ir = np.random.default_rng(seed).standard_normal(n) * np.exp(-6.91 * t / rt60)
    ir = lp(ir, damp); ir[: int(SR * 0.002)] *= np.linspace(0, 1, int(SR * 0.002))
    ir = np.concatenate([np.zeros(int(SR * pre_ms / 1000)), ir]); ir /= np.sqrt(np.sum(ir ** 2))
    y = ss.fftconvolve(x, ir)[: len(x) + len(ir) // 2]
    x2 = np.concatenate([x, np.zeros(len(y) - len(x))])
    return (1 - wet) * x2 + wet * y * (np.std(x) / (np.std(y[: len(x)]) or 1))

def change(x, pitch_ratio=1.0, formant_ratio=1.0):
    """Praat Change gender: высота (медиана x ratio) и форманты отдельно."""
    snd = parselmouth.Sound(x.astype(np.float64), SR)
    med = call(snd.to_pitch(), "Get quantile", 0, 0, 0.5, "Hertz")
    out = call(snd, "Change gender", 60, 600, formant_ratio, (med or 120) * pitch_ratio, 1.0, 1.0)
    y = out.values[0]
    return y[: len(x)] if len(y) >= len(x) else np.concatenate([y, np.zeros(len(x) - len(y))])

def semis(x, st, formant=None):
    return change(x, 2 ** (st / 12), formant if formant is not None else 2 ** (st / 36))

def world(x):
    x64 = x.astype(np.float64); f0, t = pw.harvest(x64, SR, f0_floor=55, f0_ceil=500, frame_period=5)
    return f0, pw.cheaptrick(x64, f0, t, SR), pw.d4c(x64, f0, t, SR)

def flatten(x, amount=1.0, k=1.0):
    """Сжать интонацию к медиане (1 = ровный тон робота), k сдвигает саму медиану."""
    f0, sp, ap = world(x); v = f0 > 0; med = np.median(f0[v]) if v.any() else 110
    f1 = f0.copy(); f1[v] = med * k * (f0[v] / med) ** (1 - amount)
    y = pw.synthesize(f1, sp, ap, SR, 5)
    return y[: len(x)] if len(y) >= len(x) else np.concatenate([y, np.zeros(len(x) - len(y))])

def wshift(x, st, formant=1.0):
    """Сдвиг высоты через WORLD (Praat не опускает ниже 60 Гц, а слой на октаву ниже у баса это 35-45 Гц);
    огибающая сдвигается по частоте отдельно (formant < 1 = форманты ниже, «больше тело»)."""
    f0, sp, ap = world(x)
    if formant != 1.0:
        n = sp.shape[1]; src = np.arange(n) / formant; k = np.arange(n)
        sp = np.maximum(np.stack([np.interp(src, k, r) for r in sp]), 1e-16)
        ap = np.clip(np.stack([np.interp(src, k, r) for r in ap]), 0, 1)
    y = pw.synthesize(f0 * 2 ** (st / 12), np.ascontiguousarray(sp), np.ascontiguousarray(ap), SR, 5)
    return y[: len(x)] if len(y) >= len(x) else np.concatenate([y, np.zeros(len(x) - len(y))])

def mix(*layers):
    n = max(len(l) for _, l in layers); out = np.zeros(n)
    for g, l in layers:
        out[: len(l)] += g * l
    return out

def chorus(x, cents=12, ms=14, m=0.35):
    a = semis(x, cents / 100, 1.0); b = semis(x, -cents / 100, 1.0); d = int(SR * ms / 1000)
    return mix((1 - m, x), (m / 2, np.concatenate([np.zeros(d), a])), (m / 2, np.concatenate([np.zeros(2 * d), b])))

def band_noise(n, lo, hi, level_db):
    return bp(RNG.standard_normal(n), lo, hi) * 10 ** (level_db / 20)

def fx_vox(x):
    y = bp(x, 350, 3200); y = sat(y, 2.5); y = crush(y, 10, 11025); y = bp(y, 300, 3400)
    head = band_noise(int(SR * 0.09), 500, 4000, -24) * np.linspace(1, 0.2, int(SR * 0.09))
    tail = band_noise(int(SR * 0.16), 500, 4000, -22) * np.linspace(1, 0, int(SR * 0.16)); tail[:60] += 0.25
    y = np.concatenate([head, np.zeros(int(SR * 0.04)), y, np.zeros(int(SR * 0.05)), tail])
    return y + band_noise(len(y), 400, 3500, -42) * (np.max(np.abs(x)) or 1)

def fx_magos(x):
    y = ring(x, 90, 0.18); y = comb(y, 0.7, 0.45, 0.4); y = chorus(y, 15, 12, 0.3)
    return reverb(biquad(y, "peak", 3000, 3, 1.0), 0.3, 0.1, 5, 8000, 4)

def fx_demonl1(x):  # лёгкий демон поверх голоса Qwen: чуть ниже, слабый октавный слой, без шёпота
    y = mix((1.0, semis(x, -1, 0.96)), (0.25, wshift(x, -12, 0.85)))
    return reverb(sat(y, 1.4), 1.2, 0.15, 20, 4000, 3)

def fx_magos3b(x):  # робот чуть заметнее: интонация на три четверти ровная, лёгкое гудение 60 Гц
    return fx_magos(ring(flatten(x, 0.75), 60, 0.12))

def fx_psy3b(x):  # «мысль приходит раньше слов»: чистый обратный предзвук 0.16 + LP 3200 Гц на wet
    pre = reverb(x[::-1].copy(), 1.6, 1.0, 0, 3200, 32)[::-1]
    pre = sos_filter(pre, "highpass", 160, 2)
    pre = sos_filter(pre, "lowpass", 3200, 2)
    dry = np.concatenate([np.zeros(len(pre) - len(x)), x])
    out = reverb(mix((1.0, dry), (0.16, pre)), 0.7, 0.08, 10, 3200, 33)
    return sos_filter(out, "highpass", 85, 2)

def fx_titan3b(x):  # рация погромче и пониже: тот же вокс, голос на полтона ниже, плотнее низ
    return fx_vox(biquad(sat(semis(x, -1.5, 0.95), 1.6), "low", 300, 4))

def fx_nec3b(x):  # вокодер: ровный тон, жужжащее возбуждение (меньше шума), смешан с полуровным голосом
    f0, sp, ap = world(x); v = f0 > 0; med = np.median(f0[v]) if v.any() else 100
    f1 = np.where(v, med * 0.94, 0.0)
    buzz = pw.synthesize(f1, sp, ap * 0.3, SR, 5)
    buzz = buzz[: len(x)] if len(buzz) >= len(x) else np.concatenate([buzz, np.zeros(len(x) - len(buzz))])
    y = mix((0.5, flatten(x, 0.5)), (0.55, buzz * (np.std(x) / (np.std(buzz) or 1))))
    return reverb(lp(comb(y, 2.0, 0.3, 0.2), 5000), 0.5, 0.1, 5, 5000, 36)

def speech_rms(x):
    hop = SR // 100; m = len(x) // hop
    if m == 0:
        return float(np.sqrt(np.mean(x ** 2)) or 1e-9)
    en = np.sqrt((x[: m * hop].reshape(m, hop) ** 2).mean(1)); on = en > max(1e-4, en.max() * 0.1)
    return float(np.sqrt(np.mean(en[on] ** 2)))

def finish(y, ref):
    y = y * (speech_rms(ref) / (speech_rms(y) or 1e-9))
    pk = np.max(np.abs(y)); lim = 10 ** (-1 / 20)
    if pk > lim:  # мягкий ограничитель только сверху
        y = np.where(np.abs(y) > 0.7 * lim, np.sign(y) * (0.7 * lim + 0.3 * lim * np.tanh((np.abs(y) - 0.7 * lim) / (0.3 * lim))), y)
    fade_in = min(int(SR * 0.015), len(y) // 4)
    fade_out = min(int(SR * 0.045), len(y) // 4)
    if fade_in > 1:
        y = y.copy()
        y[:fade_in] *= 0.5 * (1.0 - np.cos(np.linspace(0.0, np.pi, fade_in)))
    if fade_out > 1:
        y = y.copy()
        y[-fade_out:] *= 0.5 * (1.0 + np.cos(np.linspace(0.0, np.pi, fade_out)))
    return y.astype(np.float32)


def fx_sigillite(x):  # деликатная телепатия Сигиллита: мягкий предзвук мысли перед фразой, кристальная дикция
    pre = reverb(x[::-1].copy(), 1.25, 1.0, 0, 3600, 32)[::-1]
    dry = np.concatenate([np.zeros(len(pre) - len(x)), x])
    return reverb(mix((1.0, dry), (0.14, pre)), 0.65, 0.07, 10, 5200, 33)


CHAINS = {"demonl1": fx_demonl1, "magos3b": fx_magos3b, "psy3b": fx_psy3b, "titan3b": fx_titan3b, "nec3b": fx_nec3b, "sigillite": fx_sigillite}
FX_CACHE_VERSIONS = {"psy3b": "v3"}


def apply(x: np.ndarray, chain: str, sr: int = SR) -> np.ndarray:
    """Реплика (float, моно) -> реплика с эффектом той же частоты, float32. Шум рации каждый раз одинаковый."""
    global RNG
    if sr != SR:
        raise ValueError(f"эффекты считаются для {SR} Гц, а не {sr}")
    RNG = np.random.default_rng(17)
    x = np.asarray(x, dtype=np.float64)
    return finish(CHAINS[chain](x), x)
