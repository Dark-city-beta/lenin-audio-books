import re

q = "«Что вижу, кум! Ты всем в деревне насолил, -\nСказал тут Васька Волку. -\nКакую ж ты себе защиту здесь сулил?\nНет, в наших мужичках не столько мало толку,\nЧтоб на свою беду тебя спасли они.\nИ правы, — сам себя вини:\nЧто ты посеял — то и жни»."

inner = q.strip().strip("«").rstrip("».").strip()
m = re.match(r"^(?P<first>.*?)(?:,\s*|\.\s*|!\s*|\?\s*)[-—–]\s+(?P<remark>.*?\S)\s+[-—–]\s+(?P<second>.*)$", inner, re.DOTALL)
if m:
    print("MATCHED!")
    print("FIRST:", repr(m.group("first")))
    print("REMARK:", repr(m.group("remark")))
    print("SECOND:", repr(m.group("second")))
else:
    print("NOT MATCHED!")
