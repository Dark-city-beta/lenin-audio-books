import sys
import os
import time
import urllib.request

MODEL_DIR = "/mnt/storage2/models"
# We can use Qwen2.5-1.5B or 3B. 1.5B is fast and takes only ~980MB RAM on CPU!
# Perfect for dialogue attribution and pronoun resolution.
URL = "https://huggingface.co/Qwen/Qwen2.5-1.5B-Instruct-GGUF/resolve/main/qwen2.5-1.5b-instruct-q4_k_m.gguf"
TARGET_FILE = os.path.join(MODEL_DIR, "qwen2.5-1.5b-instruct-q4_k_m.gguf")

def main():
    os.makedirs(MODEL_DIR, exist_ok=True)
    if os.path.exists(TARGET_FILE) and os.path.getsize(TARGET_FILE) > 900 * 1024 * 1024:
        print(f"Model already exists: {TARGET_FILE} ({os.path.getsize(TARGET_FILE) / 1024 / 1024:.1f} MB)")
        return

    print(f"Starting download of {URL} to {TARGET_FILE}...")
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
    req = urllib.request.Request(URL, headers=headers)
    
    with urllib.request.urlopen(req) as response, open(TARGET_FILE + ".tmp", "wb") as out_file:
        total_length = response.headers.get('content-length')
        if total_length is None:
            print("Content-length header missing, downloading...")
            out_file.write(response.read())
        else:
            total = int(total_length)
            downloaded = 0
            block_size = 1024 * 512
            start_time = time.time()
            last_print = start_time
            
            while True:
                buffer = response.read(block_size)
                if not buffer:
                    break
                downloaded += len(buffer)
                out_file.write(buffer)
                
                now = time.time()
                if now - last_print >= 5:
                    last_print = now
                    pct = (downloaded / total) * 100
                    speed = (downloaded / (now - start_time)) / (1024 * 1024)
                    print(f"Progress: {pct:.1f}% ({downloaded / 1024 / 1024:.1f}/{total / 1024 / 1024:.1f} MB) at {speed:.2f} MB/s", flush=True)

    os.rename(TARGET_FILE + ".tmp", TARGET_FILE)
    print(f"Download complete: {TARGET_FILE} ({os.path.getsize(TARGET_FILE) / 1024 / 1024:.1f} MB)")

if __name__ == "__main__":
    main()
