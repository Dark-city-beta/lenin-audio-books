#!/usr/bin/env python3
"""Этап 3: Дедуплицированный бенчмарк и извлечение словаря ёфикатора на ё-богатых книгах WH40k.

Честное разделение на непересекающиеся выборки (без утечки данных!):
- Train-пул (ё-богатые книги вне test-набора): извлечение безусловных ё-слов и биграмм омографов.
- Test-пул (25 дедуплицированных ё-богатых книг разных авторов/переводчиков): замер Precision/Recall/F1
  при программной замене ё -> е.

Никогда не форсирует ё в словах вроде «зеленокожих» (норма через «е»).
"""
import argparse
import collections
import hashlib
import json
import os
import re
import sys
import time
from typing import Dict, List, Set, Tuple

from lxml import etree
import pymorphy3

RE_BINARY = re.compile(rb"<binary\b[^>]*>.*?</binary>", re.S | re.I)
RE_WORD = re.compile(r"[А-Яа-яЁё]+(?:-[А-Яа-яЁё]+)*")
RE_CYR_PLAIN = re.compile(r"[А-Яа-яЁё]+")

# Жёсткий чёрный список: слова, где норма через «е» или опасные омографы (никогда не ставить ё безусловно)
YO_BLACKLIST_PREFIXES = (
    "зеленокож",  # норма русского языка — зеленокожий (через е)
    "все",        # омограф все/всё
    "тем",        # омограф тем/тём
    "чем",        # омограф чем/чём
    "неб",        # небо/нёбо
    "узна",       # узнаем/узнаём
    "совершен",   # совершенный/совершённый
    "передохн",   # передохнем/передохнём
    "сел",        # сел/сёл
    "осел",       # осёл/осел
    "мел",        # мел/мёл
    "вес",        # вес/вёз
    "нес",        # нес/нёс (проверим контекст)
    "лет",        # лет/лёт
    "дел",        # дел/дёл
    "цен",        # цен/чён
    "нет",        # нет/нёт
    "ее",         # её — отдельное правило (местоимение!)
    "ему",
    "его",
    "верн",       # вернем/вернёмся -> проверим
    "берег",      # берег/берёг
    "призна",     # признаем/признаём
    "созда",      # создаем/создаём
    "переда",     # передаем/передаём
    "отда",       # отдаем/отдаём
    "изда",       # издаем/издаём
    "доста",      # достаем/достаём
    "вста",       # встаем/встаём
    "оста",       # остаем/остаёмся
    "пад",        # падеж/падёж
    "врем",       # времен/времён (проверим)
    "имен",       # имен/имён
    "знамен",     # знамен/знамён
    "племен",     # племен/племён
    "стрем",      # стрем/стремён
    "семен",      # семён/семен
    "переведен",
    "отнесен",
    "принесен",
    "произнесен",
    "внесен",
    "поднесен",
    "вынесен",
    "занесен",
    "снесен",
    "разнесен",
    "нанесен",
    "унесен",
    "донесен",
    "перенесен",
    "поверн",
    "стел",       # стелет/стёлет
    "теч",        # течь/тёчь
    "печ",        # печь/пёчь
    "леч",        # лечь/лёг
    "дешев",
    "лед",        # лед/лёд — ледник через е, но лёд/льда
    "мед",        # мед/мёд (медпункт!)
    "черт",       # черт/чёрт (черта!)
    "жест",       # жест/жёсткий
    "ведер",
    "звезд",      # звезд/звёзд — но звезда через е!
    "слез",       # слез/слёз (глагол слез vs сущ. слёз!)
    "весел",      # весел/весёлый (вёсел vs весел!)
    "несут",
    "ведут",
    "живет",
    "идет",
    "дает",
    "берет",
    "зовет",
    "ревет",
    "плывет",
    "ползет",
    "несет",
    "везет",
    "ведет",
    "кладет",
    "падет",
    "упадет",
    "пройдет",
    "придет",
    "дойдет",
    "найдет",
    "выйдет",
    "войдет",
    "уйдет",
    "сойдет",
    "отойдет",
    "подойдет",
    "перейдет",
    "зайдет",
    "обойдет",
)

# Слова, которые в современном русском всегда с ё и не имеют омографов (проверяются дополнительно через pymorphy3)
HOMOGRAPH_TARGETS = {
    "все": "всё",
    "тем": "тём",
    "чем": "чём",
    "небо": "нёбо",
    "небе": "нёбе",
    "узнаем": "узнаём",
    "совершенный": "совершённый",
    "совершенная": "совершённая",
    "совершенное": "совершённое",
    "совершенные": "совершённые",
    "совершенного": "совершённого",
    "передохнем": "передохнём",
}


def _extract_text_fast(full_path: str) -> str:
    with open(full_path, "rb") as f:
        raw = f.read()
    raw = RE_BINARY.sub(b"", raw)
    try:
        parser = etree.XMLParser(recover=True, huge_tree=True)
        root = etree.fromstring(raw, parser=parser)
        bodies = [el for el in root if isinstance(el.tag, str) and el.tag.lower().endswith("body") and "note" not in (el.get("name") or "").lower()]
        if not bodies:
            bodies = [root]
        parts = []
        for b in bodies:
            for p in b.iter():
                if isinstance(p.tag, str) and p.tag.lower().endswith("}p") or p.tag == "p":
                    t = "".join(p.itertext()).strip()
                    if t:
                        parts.append(t)
        return "\n".join(parts)
    except Exception:
        return ""


def _norm_book_title(rel_path: str) -> str:
    base = os.path.splitext(os.path.basename(rel_path))[0].lower()
    # Убираем префиксы нумерации вроде "49.04." / "03." и год "-2022"
    base = re.sub(r"^\d+(?:\.\d+)*\.", "", base)
    base = re.sub(r"-\d{4}$", "", base)
    # Берём последнюю часть после последнего дефиса (название рассказа)
    if "-" in base:
        base = base.rsplit("-", 1)[-1]
    return re.sub(r"[^a-zа-яё0-9]+", "", base)


def collect_dedup_yo_books(books_root: str, yo_json: str, max_books: int = 120) -> List[Dict]:
    """Отбирает дедуплицированные ё-богатые FB2-книги (по хэшу текста и названию)."""
    with open(yo_json, "r", encoding="utf-8") as f:
        data = json.load(f)
    # Сначала смотрим top_yo_rich_books, а если нужно больше — сканируем по yo_ratio > 0.8%
    cands = [b for b in data.get("top_yo_rich_books", []) if b["file"].lower().endswith(".fb2")]
    # Также добираем из папки если в top_yo_rich_books меньше max_books (у нас там 60 — хватит для 25 test + 30 train!)
    seen_hashes = set()
    seen_titles = set()
    dedup = []
    for b in cands:
        full = os.path.join(books_root, b["file"])
        if not os.path.exists(full):
            continue
        tkey = _norm_book_title(b["file"])
        if tkey and tkey in seen_titles:
            continue
        txt = _extract_text_fast(full)
        if len(txt) < 12000:
            continue
        # Хэш первых 3000 букв (без пробелов) надёжно ловит дубли из антологий
        norm_head = re.sub(r"\W+", "", txt[:5000].lower())[:2500]
        h = hashlib.sha1(norm_head.encode("utf-8")).hexdigest()
        if h in seen_hashes:
            continue
        seen_hashes.add(h)
        if tkey:
            seen_titles.add(tkey)
        dedup.append({
            "file": b["file"],
            "yo_ratio_pct": b["yo_ratio_pct"],
            "chars": len(txt),
            "text": txt,
        })
        if len(dedup) >= max_books:
            break
    return dedup


def mine_unconditional_yo_and_bigrams(train_books: List[Dict], morph: pymorphy3.MorphAnalyzer) -> Dict:
    """Извлекает из train-книг:
    1) Безусловные ё-слова (plain -> yo_word), где в корпусе >=99% с ё и нет омографа через «е» в pymorphy3.
    2) Частотные биграммы омографов (все/всё, тем/тём, чем/чём и др.).
    """
    form_counts: Dict[str, collections.Counter] = collections.defaultdict(collections.Counter)
    # Биграммы вокруг омографов: (target_plain, prev_word, next_word) -> Counter({'e': n, 'yo': m})
    prev_ctx = collections.defaultdict(collections.Counter)
    next_ctx = collections.defaultdict(collections.Counter)

    for b in train_books:
        toks = RE_WORD.findall(b["text"])
        lows = [t.lower() for t in toks]
        for i, w in enumerate(lows):
            if "е" in w or "ё" in w:
                plain = w.replace("ё", "е")
                form_counts[plain][w] += 1
                if plain in HOMOGRAPH_TARGETS:
                    kind = "yo" if "ё" in w else "e"
                    if i > 0:
                        prev_ctx[(plain, lows[i - 1])][kind] += 1
                    if i + 1 < len(lows):
                        next_ctx[(plain, lows[i + 1])][kind] += 1

    # Фильтруем безусловные ё-слова со строгой проверкой отсутствия омографа
    unconditional: Dict[str, str] = {}
    for plain, cnts in form_counts.items():
        if len(plain) < 3:
            continue
        if any(plain.startswith(bp) for bp in YO_BLACKLIST_PREFIXES):
            continue
        yo_forms = [(w, c) for w, c in cnts.items() if "ё" in w]
        if not yo_forms:
            continue
        yo_forms.sort(key=lambda x: -x[1])
        best_yo, yo_c = yo_forms[0]
        e_c = cnts.get(plain, 0)
        tot = yo_c + e_c
        # Требуем: встретилось >= 2 раза с ё, доля ё >= 98% (в ё-богатых книгах!)
        if yo_c < 2 or (yo_c / tot) < 0.98:
            continue
        # Строгая проверка pymorphy3: убедимся, что plain (без ё) не является самостоятельным известным е-словом!
        parses_plain = [p for p in morph.parse(plain) if p.is_known]
        # Если в известных разборах есть форма, у которой в самом словаре написание строго через 'е' (без 'ё') — это омограф!
        has_true_e_word = any(p.word == plain and "ё" not in p.word for p in parses_plain)
        # Примечание: pymorphy3 для слов с ё часто возвращает p.word с 'ё' (например 'чёрный' на запрос 'черный')!
        # Значит если ВСЕ известные разборы на запрос plain возвращают слово с 'ё' (либо слово OOV, как 'плазмомёт'),
        # то омографа через 'е' НЕТ!
        if has_true_e_word:
            continue
        unconditional[plain] = best_yo

    # Также соберём высокочастотные безопасные биграммы для все/всё
    vse_next_yo = []
    vse_next_e = []
    for (plain, nxt), cnts in next_ctx.items():
        if plain != "все":
            continue
        yc, ec = cnts["yo"], cnts["e"]
        if yc + ec >= 4:
            if yc / (yc + ec) >= 0.95:
                vse_next_yo.append((nxt, yc, ec))
            elif ec / (yc + ec) >= 0.95:
                vse_next_e.append((nxt, ec, yc))

    vse_next_yo.sort(key=lambda x: -x[1])
    vse_next_e.sort(key=lambda x: -x[1])
    return {
        "unconditional_count": len(unconditional),
        "unconditional": unconditional,
        "vse_next_yo": vse_next_yo[:80],
        "vse_next_e": vse_next_e[:80],
    }


def evaluate_yoficator(test_books: List[Dict], fn_yoficate, label: str) -> Dict:
    tp = fp = fn = 0
    fp_words = collections.Counter()
    fn_words = collections.Counter()

    for b in test_books:
        gold = b["text"]
        stripped = gold.replace("ё", "е").replace("Ё", "Е")
        pred = fn_yoficate(stripped)

        g_toks = RE_WORD.findall(gold)
        p_toks = RE_WORD.findall(pred)
        if len(g_toks) != len(p_toks):
            # Убираем плюсы из pred если mark_vse поставил вс+е
            pred_clean = pred.replace("+", "")
            p_toks = RE_WORD.findall(pred_clean)
        n = min(len(g_toks), len(p_toks))
        for i in range(n):
            gw = g_toks[i].lower()
            pw = p_toks[i].lower()
            g_yo = "ё" in gw
            p_yo = "ё" in pw
            if g_yo and p_yo:
                if gw == pw:
                    tp += 1
                else:
                    fp += 1
                    fp_words[f"{pw} (gold={gw})"] += 1
            elif p_yo and not g_yo:
                fp += 1
                fp_words[f"{pw} (gold={gw})"] += 1
            elif g_yo and not p_yo:
                fn += 1
                fn_words[gw] += 1

    prec = (tp / (tp + fp) * 100.0) if (tp + fp) else 100.0
    rec = (tp / (tp + fn) * 100.0) if (tp + fn) else 0.0
    f1 = (2 * prec * rec / (prec + rec)) if (prec + rec) else 0.0
    print(f"[{label}] TP={tp:,} FP={fp:,} FN={fn:,} | Precision={prec:.2f}% Recall={rec:.2f}% F1={f1:.2f}%")
    return {
        "label": label,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "precision_pct": round(prec, 3),
        "recall_pct": round(rec, 3),
        "f1_pct": round(f1, 3),
        "top_fp": fp_words.most_common(30),
        "top_fn": fn_words.most_common(50),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("books_root")
    ap.add_argument("yo_json")
    ap.add_argument("out_dir")
    args = ap.parse_args()

    t0 = time.monotonic()
    morph = pymorphy3.MorphAnalyzer()
    books = collect_dedup_yo_books(args.books_root, args.yo_json, max_books=60)
    print(f"Дедуплицировано ё-богатых книг: {len(books)} (за {time.monotonic()-t0:.1f}с)")

    # Честный сплит: чётные/первые 25 -> test, остальные -> train
    test_books = books[:25]
    train_books = books[25:]
    print(f"Split: test={len(test_books)} книг ({sum(b['chars'] for b in test_books)//1000}k зн.), train={len(train_books)} книг ({sum(b['chars'] for b in train_books)//1000}k зн.)")

    mined = mine_unconditional_yo_and_bigrams(train_books, morph)
    print(f"Извлечено из train: {mined['unconditional_count']} безусловных ё-слов, vse_next_yo={len(mined['vse_next_yo'])}, vse_next_e={len(mined['vse_next_e'])}")

    # Сохраняем извлечённые данные для построения src/yoficator.py
    os.makedirs(args.out_dir, exist_ok=True)
    with open(os.path.join(args.out_dir, "yoficator_mined.json"), "w", encoding="utf-8") as f:
        json.dump({
            "test_books": [b["file"] for b in test_books],
            "train_books": [b["file"] for b in train_books],
            **mined,
        }, f, ensure_ascii=False, indent=2)

    # Быстрый замер нашего базового безусловного словаря + pymorphy3-ёфикатора (только однозначные слова!)
    uncond = mined["unconditional"]
    morph_cache: Dict[str, str] = {}

    def _safe_yo_word(w_low: str) -> str:
        if w_low in uncond:
            return uncond[w_low]
        if w_low in morph_cache:
            return morph_cache[w_low]
        if "е" not in w_low or len(w_low) < 3 or any(w_low.startswith(bp) for bp in YO_BLACKLIST_PREFIXES):
            morph_cache[w_low] = w_low
            return w_low
        # Защита от 'ее' -> 'её' и омографов: через pymorphy3 меняем ТОЛЬКО если ВСЕ известные разборы дают одно и то же слово с ё
        parses = [p for p in morph.parse(w_low) if p.is_known]
        if parses:
            yo_set = {p.word for p in parses if "ё" in p.word}
            e_set = {p.word for p in parses if "ё" not in p.word}
            if len(yo_set) == 1 and not e_set:
                res = next(iter(yo_set))
                # Защита: не форсировать ё в «зеленокожих» и т.п.
                if res.replace("ё", "е") == w_low:
                    morph_cache[w_low] = res
                    return res
        morph_cache[w_low] = w_low
        return w_low

    def yoficate_v1(text: str) -> str:
        def _sub(m):
            src = m.group(0)
            low = src.lower()
            dst = _safe_yo_word(low)
            if dst == low:
                return src
            if src.isupper():
                return dst.upper()
            if src[0].isupper():
                return dst[0].upper() + dst[1:]
            return dst
        return RE_WORD.sub(_sub, text)

    rep_v1 = evaluate_yoficator(test_books, yoficate_v1, "unconditional+pymorphy3_strict")
    with open(os.path.join(args.out_dir, "yoficator_bench.json"), "w", encoding="utf-8") as f:
        json.dump(rep_v1, f, ensure_ascii=False, indent=2)
    print("Top-15 FP:", rep_v1["top_fp"][:15])
    print("Top-25 FN:", rep_v1["top_fn"][:25])


if __name__ == "__main__":
    main()
