import os
import numpy as np
import wave

SAMPLE_RATE = 48000

def save_wav(filename: str, audio: np.ndarray):
    os.makedirs(os.path.dirname(filename), exist_ok=True)
    # Normalize to -3dB peak
    peak = np.max(np.abs(audio))
    if peak > 0:
        audio = (audio / peak) * 0.7
    audio_int16 = (audio * 32767).astype(np.int16)
    with wave.open(filename, 'wb') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(audio_int16.tobytes())
    print(f"Generated jingle: {filename} ({len(audio)/SAMPLE_RATE:.1f}s)")

def make_envelope(length, attack=0.1, decay=0.3, sustain=0.5, release=1.0):
    t = np.linspace(0, 1, length)
    env = np.ones(length)
    att_samples = int(attack * length)
    rel_samples = int(release * length)
    if att_samples > 0:
        env[:att_samples] = np.linspace(0, 1, att_samples)
    if rel_samples > 0:
        env[-rel_samples:] = np.linspace(1, 0, rel_samples) ** 1.5
    return env

def generate_classic():
    # Rhodes / Piano chord: Dm7 -> G7 -> Cmaj7 progression (3.5 sec)
    duration = 3.5
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    audio = np.zeros_like(t)
    
    # Notes: C3, G3, E4, B4 (Cmaj7)
    notes = [130.81, 196.00, 329.63, 493.88]
    for i, freq in enumerate(notes):
        note_t = t - i * 0.15
        mask = note_t >= 0
        cur_t = note_t[mask]
        decay = np.exp(-cur_t * 1.2)
        # Fundamental + warm harmonics
        wave_cur = (np.sin(2 * np.pi * freq * cur_t) +
                    0.5 * np.sin(2 * np.pi * freq * 2 * cur_t) +
                    0.2 * np.sin(2 * np.pi * freq * 3 * cur_t)) * decay
        audio[mask] += wave_cur
        
    env = make_envelope(len(audio), attack=0.05, release=0.3)
    return audio * env

def generate_scifi():
    # Ambient analog pad: Suspenseful airy synth (3.8 sec)
    duration = 3.8
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    audio = np.zeros_like(t)
    
    # Frequencies: F#3, C#4, A4, E5 (F#m7)
    freqs = [185.00, 277.18, 440.00, 659.25]
    for f in freqs:
        # Detuned oscillators for lush chorus effect
        wave_cur = (np.sin(2 * np.pi * (f - 0.5) * t) +
                    np.sin(2 * np.pi * (f + 0.5) * t) +
                    0.3 * np.sin(2 * np.pi * (f * 2) * t))
        audio += wave_cur
        
    env = make_envelope(len(audio), attack=0.25, release=0.35)
    return audio * env

def generate_detective():
    # Noir / Detective: Low cello pizzicato into dark minor suspense chord (3.2 sec)
    duration = 3.2
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    audio = np.zeros_like(t)
    
    # Low staccato note A2 (110 Hz) -> D3 (146.8 Hz) -> F3 (174.6 Hz)
    times = [0.0, 0.4, 0.9]
    notes = [110.0, 146.83, 174.61]
    for i, (t0, freq) in enumerate(zip(times, notes)):
        cur_t = t - t0
        mask = cur_t >= 0
        ct = cur_t[mask]
        decay = np.exp(-ct * (3.0 if i < 2 else 1.2))
        wave_cur = (np.sin(2 * np.pi * freq * ct) + 
                    0.4 * np.sin(2 * np.pi * freq * 2 * ct) +
                    0.15 * np.sin(2 * np.pi * freq * 3 * ct)) * decay
        audio[mask] += wave_cur
        
    env = make_envelope(len(audio), attack=0.05, release=0.25)
    return audio * env

def generate_fairy_tale():
    # Music box / Celesta arpeggio (3.2 sec)
    duration = 3.2
    t = np.linspace(0, duration, int(SAMPLE_RATE * duration), endpoint=False)
    audio = np.zeros_like(t)
    
    # High bells arpeggio: G5, C6, E6, G6 (783.99, 1046.50, 1318.51, 1567.98)
    notes = [783.99, 1046.50, 1318.51, 1567.98]
    for i, freq in enumerate(notes):
        cur_t = t - i * 0.22
        mask = cur_t >= 0
        ct = cur_t[mask]
        decay = np.exp(-ct * 2.2)
        # Bell overtone formula
        wave_cur = (np.sin(2 * np.pi * freq * ct) +
                    0.4 * np.sin(2 * np.pi * freq * 2.76 * ct) +
                    0.2 * np.sin(2 * np.pi * freq * 5.4 * ct)) * decay
        audio[mask] += wave_cur
        
    env = make_envelope(len(audio), attack=0.02, release=0.25)
    return audio * env



# ---------------------------------------------------------------------------
# Отбивки 2026-12: метал-кор, ужасы, дарк фэнтези. Всё синтезируется здесь же,
# без сэмплов: гитара по Карплусу-Стронгу через дисторшн и кабинет, хор из
# гармоник с формантами «а», барабаны и литавры из шума и синусов, зал свёрткой.
# Громкость выравнивается по LUFS (речь в книгах около -20,5, отбивки -19).
# ---------------------------------------------------------------------------
import subprocess
import tempfile
from scipy.signal import butter, sosfilt, lfilter, fftconvolve

SR = SAMPLE_RATE
JINGLE_LUFS = -19.0


def _place(buf, sig, t0, gain=1.0):
    i = int(round(t0 * SR))
    if i >= len(buf) or i < 0:
        return
    n = min(len(sig), len(buf) - i)
    buf[i:i + n] += sig[:n] * gain


def _filt(x, kind, f, order=2):
    return sosfilt(butter(order, f, btype=kind, fs=SR, output="sos"), x)


def _eq(x, f, gain_db, q=1.0):
    """Колоколообразный эквалайзер (RBJ)."""
    a_ = 10 ** (gain_db / 40)
    w = 2 * np.pi * f / SR
    al = np.sin(w) / (2 * q)
    b = np.array([1 + al * a_, -2 * np.cos(w), 1 - al * a_])
    a = np.array([1 + al / a_, -2 * np.cos(w), 1 - al / a_])
    return lfilter(b / a[0], a / a[0], x)


def _rms(x):
    return float(np.sqrt(np.mean(x ** 2)) + 1e-12)


def _reverb(x, seconds=2.0, mix=0.25, damp=5000, predelay=0.015, seed=7):
    """Зал: свёртка с затухающим шумом (-60 дБ за `seconds`)."""
    rng = np.random.default_rng(seed)
    n = int(SR * seconds)
    ir = rng.standard_normal(n) * np.exp(-np.arange(n) / SR * (6.9 / seconds))
    ir = _filt(ir, "low", damp)
    ir = np.concatenate([np.zeros(int(predelay * SR)), ir])
    wet = fftconvolve(x, ir)
    dry = np.concatenate([x, np.zeros(len(wet) - len(x))])
    return dry + wet * (mix * _rms(x) / _rms(wet[:len(x)]))


def _env(n, attack, release, total=None):
    e = np.ones(n)
    a = min(n, int(attack * SR))
    r = min(n, int(release * SR))
    if a:
        e[:a] = np.linspace(0, 1, a) ** 1.5
    if r:
        e[-r:] *= np.linspace(1, 0, r) ** 2
    return e


def _ks(freq, dur, decay=0.998, bright=0.5, seed=0):
    """Щипок струны (Карплус-Стронг), считается по периодам."""
    rng = np.random.default_rng(seed)
    N = max(2, int(round(SR / freq)))
    n = int(SR * dur)
    cur = rng.uniform(-1, 1, N)
    cur -= cur.mean()
    out = np.empty((n // N + 2) * N)
    for k in range(n // N + 2):
        out[k * N:(k + 1) * N] = cur
        cur = decay * ((1 - bright) * cur + bright * np.roll(cur, 1))
    return out[:n]


def _vib_saw(freq, dur, harmonics, tilt, vib_rate, vib_cents, detune=0.0, seed=0):
    """Пила с настоящим вибрато по частоте (фаза интегрируется)."""
    rng = np.random.default_rng(seed)
    n = int(SR * dur)
    t = np.arange(n) / SR
    f0 = freq * 2 ** (detune / 1200)
    inst = f0 * 2 ** ((vib_cents / 1200) * np.sin(2 * np.pi * vib_rate * t + rng.uniform(0, 6.28)))
    phase = 2 * np.pi * np.cumsum(inst) / SR
    out = np.zeros(n)
    for k in range(1, harmonics + 1):
        fk = f0 * k
        if fk > SR / 2 - 2000:
            break
        w = (1.0 / k) * tilt(fk)
        if w < 1e-4:
            continue
        out += w * np.sin(k * phase + rng.uniform(0, 6.28))
    return out


def _noise(dur, seed=0):
    return np.random.default_rng(seed).standard_normal(int(SR * dur))


def _kick(seed=0):
    t = np.arange(int(SR * 0.45)) / SR
    f = 50 + 110 * np.exp(-t * 35)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 9)
    click = _filt(_noise(0.45, seed), "band", [2500, 7000]) * np.exp(-t * 400) * 0.5
    return body + click


def _snare(seed=0):
    t = np.arange(int(SR * 0.35)) / SR
    tone = np.sin(2 * np.pi * 185 * t) * np.exp(-t * 28) * 0.7
    nz = _filt(_noise(0.35, seed), "band", [1500, 9000]) * np.exp(-t * 16)
    return tone + nz * 1.4


def _crash(dur=2.2, seed=0):
    t = np.arange(int(SR * dur)) / SR
    nz = _filt(_noise(dur, seed), "high", 4500, 2)
    return nz * (np.exp(-t * 2.2) * 0.8 + np.exp(-t * 18) * 0.6)


def _hat(seed=0):
    t = np.arange(int(SR * 0.08)) / SR
    return _filt(_noise(0.08, seed), "high", 8000) * np.exp(-t * 70)


def _loudnorm(x, target=JINGLE_LUFS, ceiling=0.89):
    """Громкость по EBU R128 (замер ffmpeg), потом мягкий потолок по пикам."""
    x = x / (np.max(np.abs(x)) + 1e-12) * 0.5
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        path = tmp.name
    try:
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(SR)
            wf.writeframes((x * 32767).astype(np.int16).tobytes())
        out = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", path, "-af", "ebur128", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=60).stderr
    finally:
        os.unlink(path)
    lufs = float([l for l in out.splitlines() if l.strip().startswith("I:")][-1].split()[1])
    y = x * 10 ** ((target - lufs) / 20)
    peak = np.max(np.abs(y))
    if peak > ceiling:  # мягкое ограничение только верхушек
        y = np.where(np.abs(y) > ceiling * 0.8,
                     np.sign(y) * (ceiling * 0.8 + (ceiling * 0.2) * np.tanh((np.abs(y) - ceiling * 0.8) / (ceiling * 0.2))),
                     y)
    return y


def save_wav_level(filename, audio):
    os.makedirs(os.path.dirname(filename), exist_ok=True)
    audio = _loudnorm(audio)
    with wave.open(filename, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
    print(f"Generated jingle: {filename} ({len(audio) / SR:.1f}s)")


# --- Метал-кор ---------------------------------------------------------------

def _amp(x, gain=30.0, low_cut=95, cab=5200):
    """Хай-гейн усилитель: подтяжка низа, два каскада перегруза, кабинет 4x12."""
    x = _filt(x, "high", low_cut)
    x = _eq(x, 800, 7, 0.7)
    y = np.tanh(gain * x)
    y = np.tanh(2.2 * _filt(y, "high", 60))
    y = _filt(y, "low", cab, 4)
    y = _eq(y, 120, 3, 0.9)
    y = _eq(y, 450, -5, 1.1)
    y = _eq(y, 2600, 4, 1.0)
    return y


def _power_chord(root, dur, mute=False, seed=0, strum=0.007):
    out = np.zeros(int(SR * dur))
    ratios = (1.0, 1.4983, 2.0)
    for i, r in enumerate(ratios):
        if mute:
            s = _ks(root * r, dur, decay=0.985, bright=0.62, seed=seed + i)
        else:
            s = _ks(root * r, dur, decay=0.9993, bright=0.45, seed=seed + i)
        _place(out, s, i * strum, 1.0 if i == 0 else 0.8)
    if mute:
        out = _filt(out, "low", 1400) * np.exp(-np.arange(len(out)) / SR * 22) * 1.6
    rel = min(len(out), int(0.025 * SR))
    out[-rel:] *= np.linspace(1, 0, rel)
    return out


def generate_metalcore():
    bpm = 160
    st = 60 / bpm / 4                     # шестнадцатая
    D2, F2, G2, A2, Bb2, C3 = 73.42, 87.31, 98.0, 110.0, 116.54, 130.81
    # (шаг, тип, корень): P = палм-мьют, C = открытый пауэр-аккорд
    riff = [(0, "C", D2), (2, "P", D2), (3, "P", D2), (4, "P", D2), (5, "P", D2), (6, "C", F2),
            (8, "P", D2), (9, "P", D2), (10, "C", G2), (12, "P", D2), (13, "P", D2), (14, "C", Bb2),
            (16, "C", D2), (18, "P", D2), (19, "P", D2), (20, "P", D2), (21, "P", D2), (22, "C", C3),
            (24, "C", Bb2), (26, "C", A2), (28, "P", D2), (29, "P", D2), (30, "P", D2), (31, "P", D2),
            (32, "C", D2)]
    final_ring = 2.8
    total = 32 * st + final_ring + 0.4
    n = int(SR * total)

    def guitar_track(seed, jitter, detune_cents):
        g = np.zeros(n)
        gate = np.zeros(n)  # нойзгейт как у метал-кор гитаристов: рубленые паузы между чагами
        rng = np.random.default_rng(seed)
        for k, (step, kind, root) in enumerate(riff):
            nxt = riff[k + 1][0] if k + 1 < len(riff) else None
            dur = (nxt - step) * st if nxt is not None else final_ring
            if kind == "P":
                dur = min(dur, st * 0.95)
            f = root * 2 ** (detune_cents / 1200)
            ch = _power_chord(f, dur, mute=(kind == "P"), seed=seed * 100 + k)
            vel = 1.0 if kind == "C" else 0.85
            t0 = step * st + rng.uniform(-jitter, jitter)
            _place(g, ch, t0, vel * 0.35)
            if kind == "P":
                glen = st * 0.72
                shape = np.exp(-np.arange(int(SR * glen)) / SR * 9.0) * _env(int(SR * glen), 0.002, 0.014)
            elif nxt is not None:
                glen = dur - 0.012
                shape = _env(int(SR * glen), 0.002, 0.012)
            else:
                glen = final_ring
                shape = np.exp(-np.arange(int(SR * glen)) / SR * 0.55) * _env(int(SR * glen), 0.002, 0.6)
            seg = np.zeros(n)
            _place(seg, shape, t0)
            gate = np.maximum(gate, seg)
        return _amp(g) * gate

    rhythm = guitar_track(1, 0.004, -4) + guitar_track(2, 0.004, 5)

    # Лид-гитара: мелодия во втором такте и долгая нота с вибрато на финале
    lead_notes = [(16, 440.0, 2), (18, 523.25, 2), (20, 587.33, 2), (22, 698.46, 2),
                  (24, 659.26, 2), (26, 587.33, 2), (28, 523.25, 4), (32, 587.33, 0)]
    lead = np.zeros(n)
    tilt = lambda f: np.exp(-f / 3500)
    for step, f, length in lead_notes:
        dur = length * st if length else final_ring
        vib = 22 if not length else 6
        s = _vib_saw(f, dur, 30, tilt, 5.8, vib, seed=int(f))
        e = _env(len(s), 0.004, 0.03 if length else 0.9)
        if not length:  # вибрато вступает не сразу
            ramp = np.clip(np.arange(len(s)) / (0.35 * SR), 0, 1)
            s = s * (0.85 + 0.15 * ramp)
        _place(lead, s * e, step * st, 0.22)
    lead = _amp(lead, gain=18, low_cut=300, cab=6500)
    lead = _reverb(lead, seconds=1.6, mix=0.35)[:n]

    bass = np.zeros(n)
    for k, (step, kind, root) in enumerate(riff):
        nxt = riff[k + 1][0] if k + 1 < len(riff) else None
        dur = (nxt - step) * st if nxt is not None else final_ring
        if kind == "P":
            dur = min(dur, st)
        t = np.arange(int(SR * dur)) / SR
        b = (np.sin(2 * np.pi * root * t) + 0.5 * np.sin(2 * np.pi * root * 2 * t)) * np.exp(-t * (14 if kind == "P" else 1.2))
        b *= _env(len(b), 0.003, 0.02)
        _place(bass, np.tanh(2.0 * b), step * st, 0.5)
    bass = _filt(bass, "low", 380)

    drums = np.zeros(n)
    for step, kind, _ in riff:
        _place(drums, _kick(step), step * st, 0.9)
    for step in (8, 24, 32):
        _place(drums, _snare(step), step * st, 0.75)
    for step in (0, 16, 32):
        _place(drums, _crash(2.6 if step == 32 else 1.6, step), step * st, 0.45)
    for step in range(0, 32, 2):
        if step not in (0, 16):
            _place(drums, _hat(step), step * st, 0.22 if step % 4 else 0.3)
    drums = _reverb(drums, seconds=0.9, mix=0.12, damp=7000)[:n]

    mix = rhythm * 0.85 + lead * 0.55 + bass * 0.55 + drums * 1.0
    mix = _filt(mix, "high", 35)
    mix *= _env(len(mix), 0.002, 1.2)
    return mix


# --- Ужасы ---------------------------------------------------------------------

def generate_horror():
    total = 6.8
    n = int(SR * total)
    t = np.arange(n) / SR
    mix = np.zeros(n)

    # Гул: D1 и D2 с биением, плюс низкий шум
    drone = (np.sin(2 * np.pi * 36.7 * t) + 0.7 * np.sin(2 * np.pi * 73.4 * t) + 0.5 * np.sin(2 * np.pi * 74.3 * t))
    rumble = _filt(np.cumsum(_noise(total, 3)) * 0.02, "low", 110)
    rumble -= _filt(rumble, "low", 15)
    swell = np.clip(t / 3.5, 0, 1) ** 1.8
    mix += (drone * 0.5 + rumble * 2.0) * swell * (t < 4.25)

    # Кластер струнных: D3 Eb3 Ab3 A3 (малая секунда и тритон), тремоло, крещендо
    tilt = lambda f: np.exp(-f / 1800)
    cluster = np.zeros(n)
    for i, f in enumerate((146.83, 155.56, 207.65, 220.0, 293.66)):
        s = _vib_saw(f, 4.3, 24, tilt, 4.5 + i * 0.6, 14, detune=(-6, 5, -3, 7, 0)[i], seed=10 + i)
        trem = 1 - 0.35 * (0.5 + 0.5 * np.sin(2 * np.pi * (7.5 + i * 0.4) * np.arange(len(s)) / SR))
        cres = np.clip(np.arange(len(s)) / (3.6 * SR), 0, 1) ** 2.2
        _place(cluster, s * trem * cres, 0.4, 0.22)
    mix += _filt(cluster, "low", 2400)

    # Стеклянный скрежет: негармонические обертоны, медленно ползут вниз
    glass = np.zeros(n)
    seg = np.arange(int(SR * 3.2)) / SR
    glide = 1.0 - 0.06 * (seg / 3.2)
    for r, a in ((1.0, 1.0), (1.47, 0.6), (2.09, 0.45), (2.56, 0.3), (3.91, 0.15)):
        ph = 2 * np.pi * np.cumsum(1180 * r * glide * (1 + 0.004 * np.sin(2 * np.pi * 6.3 * seg * r))) / SR
        glass_part = a * np.sin(ph)
        _place(glass, glass_part * np.sin(np.pi * seg / 3.2) ** 2, 0.9, 0.05)
    mix += glass

    # Сердцебиение, ускоряется
    def thump(f, dec):
        tt = np.arange(int(SR * 0.4)) / SR
        return (np.sin(2 * np.pi * f * tt) + 0.6 * np.sin(2 * np.pi * f * 0.5 * tt)) * np.exp(-tt * dec)
    for t0, gap, g in ((0.7, 0.26, 0.55), (1.75, 0.24, 0.7), (2.7, 0.22, 0.85), (3.5, 0.2, 1.0)):
        _place(mix, thump(58, 18), t0, g)
        _place(mix, thump(52, 22), t0 + gap, g * 0.75)

    # Обратная волна шума в удар
    rise = _filt(_noise(0.8, 5), "band", [300, 6000]) * (np.linspace(0, 1, int(SR * 0.8)) ** 3)
    _place(mix, rise, 3.45, 0.45)

    # «Браам»: низкая медь с раскрывающимся фильтром, удар, металл
    hit_len = total - 4.25
    ht = np.arange(int(SR * hit_len)) / SR
    brass = sum(_vib_saw(f, hit_len, 40, lambda f: 1.0, 3.0, 5, seed=30 + i) for i, f in enumerate((36.71, 73.42, 110.0, 146.83)))
    cut = 300 + 2200 * np.exp(-ht * 3.0)
    # фильтр с переменным срезом: по кусочкам
    out = np.zeros_like(brass)
    blk = 2048
    zi = None
    for k in range(0, len(brass), blk):
        sos = butter(2, float(cut[k]), btype="low", fs=SR, output="sos")
        if zi is None:
            zi = np.zeros((sos.shape[0], 2))
        from scipy.signal import sosfilt as _sf
        out[k:k + blk], zi = _sf(sos, brass[k:k + blk], zi=zi)
    brass = np.tanh(out * 0.6) * np.exp(-ht * 0.9)
    _place(mix, brass, 4.25, 0.9)
    boom_f = 35 + 60 * np.exp(-ht * 12)
    boom = np.sin(2 * np.pi * np.cumsum(boom_f) / SR) * np.exp(-ht * 2.2)
    _place(mix, boom, 4.25, 1.2)
    metal = _filt(_noise(1.5, 9), "band", [900, 4200]) * np.exp(-np.arange(int(SR * 1.5)) / SR * 6)
    _place(mix, metal, 4.25, 0.35)

    mix = _reverb(mix, seconds=3.0, mix=0.4, damp=3500, predelay=0.03)
    mix = mix[:int(SR * 7.6)]
    mix = _filt(mix, "high", 25)
    return mix * _env(len(mix), 0.01, 1.6)


# --- Дарк фэнтези ------------------------------------------------------------

def _formant_tilt(formants):
    def w(f):
        g = sum(a * np.exp(-((f - fc) / bw) ** 2) for fc, bw, a in formants)
        return (g + 0.004) * (f < 4500)
    return w


VOWEL_A_MALE = ((650, 110, 1.0), (1080, 120, 0.55), (2650, 200, 0.22), (2900, 220, 0.12))
VOWEL_O_MALE = ((460, 100, 1.0), (840, 120, 0.5), (2600, 200, 0.12))


def _choir_note(f, dur, vowel, seed):
    voices = []
    for v, det in enumerate((-9, -3, 4, 10)):
        s = _vib_saw(f, dur, 60, _formant_tilt(vowel), 5.0 + 0.3 * v, 18, detune=det, seed=seed * 10 + v)
        voices.append(s)
    s = sum(voices)
    breath = _filt(_noise(dur, seed), "band", [600, 3000]) * 0.02
    return _filt(s + breath, "low", 3800) * _env(len(s), 0.4, 0.6)


def generate_dark_fantasy():
    total = 6.9
    n = int(SR * total)
    mix = np.zeros(n)
    # (начало, длительность, бас, струнные, хор, гласная)
    chords = [
        (0.0, 1.75, 73.42, (146.83, 174.61, 220.0), (146.83, 174.61, 220.0), VOWEL_O_MALE),   # Dm
        (1.6, 1.55, 58.27, (116.54, 146.83, 174.61), (174.61, 233.08, 293.66), VOWEL_A_MALE),  # Bb
        (3.0, 1.35, 55.0, (110.0, 138.59, 164.81), (164.81, 220.0, 277.18), VOWEL_A_MALE),    # A (гармонический минор)
        (4.2, 2.7, 73.42, (146.83, 174.61, 220.0), (146.83, 220.0, 293.66, 174.61), VOWEL_A_MALE),  # Dm
    ]
    str_tilt = lambda f: np.exp(-f / 2200)
    for i, (t0, dur, bass, strings, choir, vowel) in enumerate(chords):
        last = i == len(chords) - 1
        rel = 0.9 if last else 0.55
        dur = dur if last else dur + 0.4  # внахлёст со следующим аккордом, без провала
        lo = _vib_saw(bass, dur, 30, str_tilt, 4.6, 8, seed=40 + i) + _vib_saw(bass * 2, dur, 30, str_tilt, 5.1, 8, seed=50 + i)
        _place(mix, lo * _env(len(lo), 0.2, rel), t0, 0.32)
        for j, f in enumerate(strings):
            s = _vib_saw(f, dur, 30, str_tilt, 5.3, 12, detune=(-5, 4, 0)[j % 3], seed=60 + i * 5 + j)
            _place(mix, s * _env(len(s), 0.18, rel), t0, 0.14)
        for j, f in enumerate(choir):
            c = _choir_note(f, dur + 0.15, vowel, seed=70 + i * 5 + j)
            _place(mix, c, t0, 0.05)

        # литавры на смену аккорда (на последнем аккорде дробь и удар)
        def timp(f, dec=1.6, g=1.0):
            tt = np.arange(int(SR * 1.8)) / SR
            body = np.sin(2 * np.pi * np.cumsum(f * (1 + 0.04 * np.exp(-tt * 12))) / SR)
            body += 0.35 * np.sin(2 * np.pi * np.cumsum(f * 1.5 * np.ones_like(tt)) / SR)
            hit = _filt(_noise(1.8, int(f)), "low", 900) * np.exp(-tt * 30) * 0.8
            return (body * np.exp(-tt * dec) + hit) * g
        if i == len(chords) - 1:
            for k in range(6):
                _place(mix, timp(73.42, 6, 0.25 + 0.08 * k), t0 - 0.36 + k * 0.06, 0.6)
        _place(mix, timp(bass if bass > 60 else bass * 2), t0, 0.75)

    # погребальный колокол в начале и в финале
    def bell(f, dur=4.0):
        tt = np.arange(int(SR * dur)) / SR
        parts = ((0.5, 1.0, 0.9), (1.0, 0.8, 1.3), (1.183, 0.5, 1.8), (1.506, 0.35, 2.2), (2.0, 0.3, 2.6), (2.514, 0.18, 3.4), (2.662, 0.15, 3.8))
        return sum(a * np.sin(2 * np.pi * f * r * tt) * np.exp(-tt * d) for r, a, d in parts)
    _place(mix, bell(293.66), 0.0, 0.18)
    _place(mix, bell(293.66), 4.2, 0.22)

    mix = _reverb(mix, seconds=3.2, mix=0.45, damp=4200, predelay=0.035)
    mix = mix[:int(SR * 7.8)]
    mix = _filt(mix, "high", 30)
    return mix * _env(len(mix), 0.005, 1.8)


EXTRA_JINGLES = {
    "metal": generate_metalcore,
    "horror": generate_horror,
    "darkfantasy": generate_dark_fantasy,
}


def main():
    """Без аргументов пересобирает все отбивки; можно назвать нужные: metal horror darkfantasy."""
    import sys
    target_dir = "assets/jingles"
    only = set(sys.argv[1:])
    basic = {"classic": generate_classic, "scifi": generate_scifi, "detective": generate_detective, "tale": generate_fairy_tale}
    for name, fn in basic.items():
        if not only or name in only:
            save_wav(os.path.join(target_dir, f"jingle_{name}.wav"), fn())
    for name, fn in EXTRA_JINGLES.items():
        if not only or name in only:
            save_wav_level(os.path.join(target_dir, f"jingle_{name}.wav"), fn())
    print("All jingles generated successfully!")

if __name__ == "__main__":
    main()
