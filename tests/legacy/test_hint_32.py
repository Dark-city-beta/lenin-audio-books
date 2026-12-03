import os
os.chdir("/home/dark/lenin_audio_books")
from src.role_assigner import extract_speaker_smart

hint = "приказал хозяин и, обернувшись к стоящей рядом с ним за стойкой продавщице, попросил: - Зина, отведи мальчика в судомойню, скажи Фросеньке, чтобы дала ему работу вместо Гришки."
spk, gen, addr = extract_speaker_smart(hint, is_leading=False)
print(f"is_leading=False: spk={spk}, gen={gen}, addr={addr}")
spk_t, gen_t, addr_t = extract_speaker_smart(hint, is_leading=True)
print(f"is_leading=True:  spk={spk_t}, gen={gen_t}, addr={addr_t}")