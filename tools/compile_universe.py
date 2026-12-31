#!/usr/bin/env python3
"""Компилятор мастер-словаря вселенной (universes/<name>.canon.yaml -> universes/<name>.stress.txt)
+ BPE-аудит под токенизатор Qwen3-TTS.

Использование:
    python tools/compile_universe.py universes/warhammer40k.canon.yaml universes/warhammer40k.stress.txt \
        --corpus-oov data/corpus_audit/oov_terms.tsv
    python tools/compile_universe.py universes/warhammer40k.canon.yaml --bpe-audit "<path_to_qwen_tokenizer>" \
        --bpe-out data/corpus_audit/bpe_audit_report.json
"""
import argparse
import json
import os
import re
import sys
from typing import Dict, List, Optional, Tuple

import yaml

VOWELS = "аеёиоуыэюяАЕЁИОУЫЭЮЯ"
PLUS_VOWEL_RE = re.compile(r"\+([аеёиоуыэюяАЕЁИОУЫЭЮЯ])")


def _strip_stress(w: str) -> str:
    return w.replace("+", "")


def _place_stress_on_alias(alias: str, canon_stressed: str) -> str:
    """Переносит позицию ударения '+' с canon_stressed на похожий alias, если в alias '+' ещё не указан."""
    if "+" in alias or "ё" in alias.lower():
        return alias
    # Индекс ударной гласной в canon_stressed (считая только гласные)
    m = PLUS_VOWEL_RE.search(canon_stressed)
    if not m:
        return alias
    target_v_idx = sum(1 for ch in canon_stressed[: m.start()] if ch in VOWELS)
    v_positions = [i for i, ch in enumerate(alias) if ch in VOWELS]
    if not v_positions:
        return alias
    idx = min(target_v_idx, len(v_positions) - 1)
    pos = v_positions[idx]
    return alias[:pos] + "+" + alias[pos:]


def _to_qwen_acute(stressed: str) -> str:
    t = stressed.replace("+ё", "ё").replace("+Ё", "Ё")
    return PLUS_VOWEL_RE.sub(lambda m: m.group(1) + "\u0301", t).replace("+", "")


def _load_corpus_forms(tsv_path: Optional[str]) -> Dict[str, List[str]]:
    """Загружает реально встретившиеся формы из oov_terms.tsv: stem_or_word_lower -> [forms]."""
    out: Dict[str, List[str]] = {}
    if not tsv_path or not os.path.exists(tsv_path):
        return out
    with open(tsv_path, "r", encoding="utf-8") as f:
        header = f.readline()
        for line in f:
            parts = line.rstrip("\n").split("\t")
            if len(parts) < 5:
                continue
            rep, stem, _freq, _books, forms_str = parts[:5]
            forms = [x.split(":", 1)[0].strip() for x in forms_str.split(",") if ":" in x]
            for key in (rep.lower(), stem.lower()):
                if key:
                    out.setdefault(key, []).extend(forms)
    return out


def compile_yaml(yaml_path: str, out_txt: str, corpus_oov: Optional[str] = None,
                 canon_replace_override: Optional[bool] = None) -> Dict:
    with open(yaml_path, "r", encoding="utf-8") as f:
        cfg = yaml.safe_load(f) or {}

    canon_replace = cfg.get("canon_replace", False)
    if canon_replace_override is not None:
        canon_replace = canon_replace_override

    corpus_forms = _load_corpus_forms(corpus_oov)
    title = cfg.get("title", "Warhammer 40 000")
    series = cfg.get("series") or []
    markers = cfg.get("markers") or []
    rules = cfg.get("rules") or []

    lines: List[str] = [
        f"# Ударения вселенной {title}: скомпилировано из {os.path.basename(yaml_path)} (tools/compile_universe.py).",
        "# Формат: слово = сл+ово (знак + перед ударной гласной) или слово => как читать.",
        f"# Режим canon_replace: {'ON' if canon_replace else 'OFF (бережный режим)'}.",
        "#",
        "# серии: " + ", ".join(series),
        "# признаки: " + ", ".join(markers),
    ]
    if rules:
        lines.append("# правила: " + ", ".join(rules))
    lines.append("")

    seen_stress: Dict[str, str] = {}
    seen_say: Dict[str, str] = {}
    stress_lines: List[str] = []
    say_lines: List[str] = []
    stats = {"terms": 0, "stress_entries": 0, "say_entries": 0, "corpus_forms_matched": 0}

    # 1. Базовые проверенные записи из секции legacy_stress / terms
    for item in cfg.get("terms") or []:
        if not isinstance(item, dict):
            continue
        stats["terms"] += 1
        canon = str(item.get("canon") or "").strip()
        word = str(item.get("word") or _strip_stress(canon)).strip()
        if not word or not canon:
            continue
        is_say = bool(item.get("say", False))
        # Проверка: если символы без '+' и без учёта регистра различаются (например Астартес -> Аст+артэс), это всегда =>
        if _strip_stress(canon).lower() != word.lower():
            is_say = True
        inflect = bool(item.get("inflect", True))
        allow_replace = bool(item.get("canon_replace", False)) and canon_replace

        if is_say:
            if word not in seen_say:
                seen_say[word] = canon
                say_lines.append(f"{word} => {canon}")
                stats["say_entries"] += 1
        else:
            if word.lower() not in seen_stress:
                seen_stress[word.lower()] = canon
                stress_lines.append(f"{word} = {canon}")
                stats["stress_entries"] += 1

        # Подсчёт совпадений с корпусом (для отчёта покрытия)
        if inflect and word.lower() in corpus_forms:
            stats["corpus_forms_matched"] += len(set(corpus_forms[word.lower()]))

        # Обработка aliases
        for al in item.get("aliases") or []:
            al_str = str(al).strip()
            if not al_str:
                continue
            al_plain = _strip_stress(al_str)
            if allow_replace:
                # Однозначная замена дубля на канон (только при включенном canon_replace)
                if al_plain not in seen_say:
                    seen_say[al_plain] = canon
                    say_lines.append(f"{al_plain} => {canon}")
                    stats["say_entries"] += 1
            elif is_say and _strip_stress(canon).lower() != al_plain.lower():
                # Фонетическое правило (например Керз => Кёрз)
                target = _place_stress_on_alias(al_str, canon) if al_plain.lower() == _strip_stress(al_str).lower() else al_str
                if al_plain.lower() == "керз":
                    target = canon
                if al_plain not in seen_say:
                    seen_say[al_plain] = target
                    say_lines.append(f"{al_plain} => {target}")
                    stats["say_entries"] += 1
            else:
                al_stressed = _place_stress_on_alias(al_str, canon)
                if al_plain.lower() not in seen_stress:
                    seen_stress[al_plain.lower()] = al_stressed
                    stress_lines.append(f"{al_plain} = {al_stressed}")
                    stats["stress_entries"] += 1

    # 2. Специальные правила «Как читать» (аббревиатуры, кличи, омонимы)
    for raw_say in cfg.get("sayings") or []:
        if isinstance(raw_say, dict):
            w = str(raw_say.get("word") or "").strip()
            s = str(raw_say.get("say") or "").strip()
            if w and s and w not in seen_say:
                seen_say[w] = s
                say_lines.append(f"{w} => {s}")
                stats["say_entries"] += 1

    lines.append("# === Словарь ударений (слово = сл+ово) ===")
    lines.extend(stress_lines)
    lines.append("")
    lines.append("# === Как читать (слово => фонетика) ===")
    lines.extend(say_lines)
    lines.append("")

    if out_txt:
        tmp = out_txt + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        os.replace(tmp, out_txt)
    return stats


def run_bpe_audit(stress_txt: str, tokenizer_path: str, out_json: Optional[str] = None) -> Dict:
    """Прогоняет все слова словаря с combining acute (U+0301) через реальный BPE-токенизатор Qwen3-TTS."""
    from transformers import AutoTokenizer
    tok = AutoTokenizer.from_pretrained(tokenizer_path, local_files_only=True)

    words: List[Tuple[str, str]] = []
    with open(stress_txt, "r", encoding="utf-8") as f:
        for raw in f:
            line = raw.split("#", 1)[0].strip()
            if not line:
                continue
            if "=>" in line:
                k, v = [x.strip() for x in line.split("=>", 1)]
                if "+" in v and " " not in v and "-" not in v:
                    words.append((k, v))
            elif "=" in line:
                k, v = [x.strip() for x in line.split("=", 1)]
                if "+" in v:
                    words.append((k, v))

    # Также проверяем типичные частые слова с рискованными сочетаниями ('его', 'ого', 'безопасн', 'категор')
    extra_probes = [
        ("Категория", "Катег+ория"),
        ("безопасное", "безоп+асное"),
        ("безопасность", "безоп+асность"),
        ("легендарный", "легенд+арный"),
        ("благородный", "благор+одный"),
        ("переговоры", "перегов+оры"),
    ]
    seen_w = {v for _, v in words}
    for k, v in extra_probes:
        if v not in seen_w:
            words.append((k, v))

    flagged = []
    checked = 0
    for src_w, stressed in words:
        checked += 1
        plain = _strip_stress(stressed)
        q_stressed = _to_qwen_acute(stressed)
        if "\u0301" not in q_stressed:
            continue
        ids_p = tok.encode(plain, add_special_tokens=False)
        ids_s = tok.encode(q_stressed, add_special_tokens=False)
        pcs_p = [tok.decode([i]) for i in ids_p]
        pcs_s = [tok.decode([i]) for i in ids_s]

        reasons = []
        # 1. Ложный фонетический токен 'его'/'ого' прямо перед ударением (как Кат-его-́-рия -> Кативория!)
        for idx, pc in enumerate(pcs_s):
            if pc == "\u0301" and idx > 0 and pcs_s[idx - 1].lower() in ("его", "ого") and not plain.lower().endswith(("его", "ого")):
                reasons.append(f"false_ego_token:{pcs_s[idx-1]}")
        # 2. Сильное дробление (рост >= +3 токена и при этом >=4 однобуквенных кириллических фрагментов)
        delta = len(pcs_s) - len(pcs_p)
        single_cyr = sum(1 for pc in pcs_s if len(pc) == 1 and pc.isalpha())
        if delta >= 3 and single_cyr >= 4 and len(pcs_p) <= 4:
            reasons.append(f"heavy_fragmentation:+{delta},singles={single_cyr}")

        if reasons:
            flagged.append({
                "word": src_w,
                "stressed": stressed,
                "plain_tokens": pcs_p,
                "stressed_tokens": pcs_s,
                "delta": delta,
                "reasons": reasons,
            })

    report = {
        "tokenizer": tokenizer_path,
        "checked_words": checked,
        "flagged_count": len(flagged),
        "flagged": flagged,
    }
    if out_json:
        os.makedirs(os.path.dirname(os.path.abspath(out_json)), exist_ok=True)
        with open(out_json, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    return report


def main():
    ap = argparse.ArgumentParser(description="Компилятор canon.yaml -> stress.txt и BPE-аудит Qwen3-TTS")
    ap.add_argument("input_path", help="Путь к .canon.yaml (или .stress.txt при --bpe-audit-only)")
    ap.add_argument("out_txt", nargs="?", default="", help="Выходной .stress.txt")
    ap.add_argument("--corpus-oov", default="", help="Путь к oov_terms.tsv из Этапа 1")
    ap.add_argument("--canon-replace", action="store_true", help="Включить замену однозначных дублей")
    ap.add_argument("--bpe-audit", default="", help="Путь к локальной папке токенизатора Qwen3-TTS")
    ap.add_argument("--bpe-out", default="", help="JSON-файл для сохранения отчёта BPE-аудита")
    args = ap.parse_args()

    target_txt = args.out_txt
    if args.input_path.endswith((".yaml", ".yml")):
        stats = compile_yaml(
            args.input_path,
            target_txt,
            corpus_oov=args.corpus_oov or None,
            canon_replace_override=True if args.canon_replace else None,
        )
        print(f"[compile] OK: {stats}")
    else:
        target_txt = args.input_path

    if args.bpe_audit:
        rep = run_bpe_audit(target_txt, args.bpe_audit, args.bpe_out or None)
        print(f"[bpe-audit] checked={rep['checked_words']}, flagged={rep['flagged_count']}")
        for it in rep["flagged"][:25]:
            print(f"  FLAG {it['stressed']}: {it['plain_tokens']} -> {it['stressed_tokens']} ({', '.join(it['reasons'])})")


if __name__ == "__main__":
    main()
