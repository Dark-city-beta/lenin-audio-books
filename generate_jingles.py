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

def main():
    target_dir = "assets/jingles"
    os.makedirs(target_dir, exist_ok=True)
    save_wav(os.path.join(target_dir, "jingle_classic.wav"), generate_classic())
    save_wav(os.path.join(target_dir, "jingle_scifi.wav"), generate_scifi())
    save_wav(os.path.join(target_dir, "jingle_detective.wav"), generate_detective())
    save_wav(os.path.join(target_dir, "jingle_tale.wav"), generate_fairy_tale())
    print("All jingles generated successfully!")

if __name__ == "__main__":
    main()
