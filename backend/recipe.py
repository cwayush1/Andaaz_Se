"""Build a draft without turning an uncertain gesture into an invented measurement."""

import json
import re
from collections import defaultdict

from ml.src.align import align

from .config import ROOT
from .models import ClipError

MODEL = json.loads((ROOT / "ml/models/model.json").read_text())
FOODS = {
    "carrots": "carrots?|gajar|गाजर",
    "ghee": "ghee|घी",
    "milk": "milk|doodh|dudh|दूध",
    "cardamom": "cardamom|elaichi|इलायची",
    "sugar": "sugar|cheeni|chini|चीनी",
    "almonds": "almonds?|badam|बादाम",
    "pistachios": "pistachios?|pista",
    "raisins": "raisins?|kishmish",
    "cashews": "cashews?|kaju",
    "semolina": "suji|sooji|semolina",
    "wheat flour": "wheat flour|atta",
    "flour": "flour|maida",
    "saffron": "saffron|kesar",
    "butter": "butter|makhan",
    "oil": "oil|tel|तेल",
    "water": "water|paani|pani|पानी",
    "salt": "salt|namak|नमक",
    "cumin": "cumin|jeera",
    "coriander": "coriander|cilantro|dhania",
    "black pepper": "black pepper",
    "garlic": "garlic|lehsun",
    "ginger": "ginger|adrak",
    "turmeric": "turmeric|haldi",
    "onion": "onions?|pyaaz|pyaz",
    "tomato": "tomato(?:es)?|tamatar",
    "potato": "potato(?:es)?|aloo",
    "rice": "rice|chawal",
    "yogurt": "yogh?urt|curd|dahi",
    "paneer": "paneer",
    "lentils": "lentils?|daal|dal",
    "eggs": "eggs?",
    "tea": "tea(?: leaves)?|chai",
    "chilli": "chill?i(?:es)?|mirch",
    "cream": "cream|malai",
    "chicken": "chicken",
    "cinnamon": "cinnamon|dalchini",
    "lemon": "lemons?|nimbu",
    "coconut": "coconut",
    "mustard seeds": "mustard seeds",
    "chickpeas": "chickpeas?|chana",
    "garam masala": "garam masala",
    "bread": "bread",
    "baking powder": "baking powder",
    "honey": "honey",
}
FOOD = re.compile(r"(?<!\w)(?:" + "|".join(FOODS.values()) + r")(?!\w)", re.IGNORECASE)
NUM = r"(?:\d+\s+\d+/\d+|\d+/\d+|\d+(?:\.\d+)?|half(?: a)?|one|two|three|four|five|six|a quarter(?: of a)?)"
UNIT = r"(?:tsp|tbsp|teaspoons?|tablespoons?|cups?|grams?|kg|g|ml|lit(?:er|re)s?|bowls?|pinches|pinch|cloves?)"
AMOUNT = re.compile(
    r"(?<![\w./])("
    + NUM
    + r"(?:\s*(?:to|–|-)\s*"
    + NUM
    + r")?\s*"
    + UNIT
    + r")\s*(?:of\s+)?(?:(?:finely|grated|chopped|fresh|whole|warm|ground)\s+){0,3}$",
    re.IGNORECASE,
)
VAGUE = re.compile(
    r"\b(?:some|a little|a bit|pinch|handful|to taste|this much|like this|thod[ai]?|thod[ai] sa)\b|थोड़|थोड",
    re.IGNORECASE,
)
CUE = re.compile(r"\b(?:until|till|once|when|as soon as)\s+([^.!?]+)", re.IGNORECASE)
ACTION = re.compile(
    r"\b(add|grate|chop|mix|roast|cook|pour|heat|stir|fry|boil|simmer|fold|serve|garnish|wash|peel|melt|knead|sprinkle|slice|turn|whisk|drain|cover|bake|let|keep|wait|put|cut|season|crush|blend|reduce|soak|strain|remove)\b",
    re.IGNORECASE,
)


def unsupported_units(instruction, quote):
    # A number on its own is insufficient. "2 tsp" cannot support "2 tbsp".
    def amounts(text):
        return {
            re.sub(r"\s+", "", m[0].lower())
            for m in re.finditer(rf"(?<![\w./]){NUM}\s*{UNIT}\b", text, re.IGNORECASE)
        }

    return bool(amounts(instruction) - amounts(quote))


def ingredients(segments):
    seen = defaultdict(list)
    for seg in segments:
        previous = 0
        for match in FOOD.finditer(seg["text"]):
            name = next(k for k, v in FOODS.items() if re.fullmatch(v, match[0], re.IGNORECASE))
            left = seg["text"][previous : match.start()]
            previous = match.end()
            amount = AMOUNT.search(left)
            if amount and not re.search(
                r"(?:less than|more than|about|around|nearly)\s*$",
                left[: amount.start()],
                re.IGNORECASE,
            ):
                seen[name].append(amount[1])
            elif not seen[name] or re.search(
                r"\b(?:add|pour|more|another|remaining|extra|rest|put)\b", left, re.I
            ):
                seen[name].append("")
    return [
        {"name": name, "amount": values[0] if len(values) == 1 else ""}
        for name, values in seen.items()
    ]


def parse_notes(text, duration):
    """A transcript correction is explicit and timestamped, never spread evenly across a clip."""
    rows = []
    for line in text.strip().splitlines():
        if not line.strip():
            continue
        m = re.fullmatch(r"\s*(\d{1,2}):([0-5]\d)\s+(.{1,900})", line)
        if not m:
            raise ClipError("Start each transcript line with a time, for example 00:03 Add milk.")
        t = int(m[1]) * 60 + int(m[2])
        if t >= duration or (rows and rows[-1]["start_s"] >= t):
            raise ClipError("Use increasing timestamps within the length of the clip.")
        if rows:
            rows[-1]["end_s"] = t
        rows.append({"start_s": t, "end_s": duration, "text": m[3].strip()})
    if not 1 <= len(rows) <= 60:
        raise ClipError("Use 1–60 timestamped lines.")
    return rows


def draft(title, segments, duration, frames=(), actions=None, items=None, method="cpu"):
    if not segments:
        raise ClipError(
            "We couldn't hear any speech. Add a timestamped transcript or record closer to the cook."
        )
    if actions is None:
        actions = []
        for i, seg in enumerate(segments):
            text = seg["text"].strip()
            if method != "notes" and not (
                ACTION.search(text) or FOOD.search(text) or CUE.search(text) or VAGUE.search(text)
            ):
                continue
            instruction = re.sub(
                r"^(?:(?:okay|so|now|then|next|and|first)[, ]+|(?:we(?:'ll| will)?|i(?:'ll| will)?) (?:are going to |am going to )?)+",
                "",
                text,
                flags=re.IGNORECASE,
            )
            instruction = instruction or text
            cue = CUE.search(text)
            actions.append(
                {
                    "ids": [i],
                    "instruction": instruction[0].upper() + instruction[1:],
                    "cue": cue[0][:500] if cue else "",
                }
            )
        if not actions:
            actions = [
                {"ids": [i], "instruction": s["text"], "cue": ""} for i, s in enumerate(segments)
            ]
    sources = []
    steps = []
    for action in actions:
        ids = sorted(set(action["ids"]))
        if not ids or min(ids) < 0 or max(ids) >= len(segments):
            continue
        group = [segments[i] for i in ids]
        quote = " ".join(s["text"] for s in group)
        start, end = group[0]["start_s"], group[-1]["end_s"]
        if not 0 <= start < duration:
            continue
        end = max(start, min(end, duration))
        flags = list(action.get("flags", []))
        if VAGUE.search(quote):
            flags.append("Check the gesture. No exact amount assumed.")
        instruction = action["instruction"].strip()
        if not instruction:
            continue
        if set(re.findall(r"\d+(?:[./]\d+)?", instruction)) - set(
            re.findall(r"\d+(?:[./]\d+)?", quote)
        ):
            flags.append("Number missing from the cited speech.")
            instruction = quote
        elif unsupported_units(instruction, quote):
            flags.append("Amount or unit missing from the cited speech.")
            instruction = quote
        # Rank semantic captions only. Time alone is never called a model match.
        candidate = align(
            [{"text": action.get("translation") or quote, "start_s": start, "end_s": end}],
            frames,
            MODEL,
        )[0]
        frame = candidate["frame"]
        moment = frame["timestamp_s"] if frame else action.get("moment", (start + end) / 2)
        if not 0 <= moment < duration or moment < start - 8 or moment > end + 8:
            moment = (start + end) / 2
            frame = None
        if frames and not frame:
            flags.append("Weak visual match. Check the nearby frames.")
        sources.append(
            {
                "quote": quote,
                "start": round(start, 2),
                "end": round(end, 2),
                "flags": flags,
                "caption": frame["description"] if frame else "",
                "matched": frame is not None,
                "suggested": round(moment, 2),
                "translation": action.get("translation", ""),
            }
        )
        steps.append(
            {
                "source": len(sources) - 1,
                "instruction": instruction[:1200],
                "cue": action.get("cue", "")[:500],
                "moment": min(duration, round(moment, 2)),
                "checked": False,
            }
        )
    if not steps:
        raise ClipError(
            "No steps could be linked to the recording. Try adding timestamped notes."
        )
    if len(steps) > 80:
        raise ClipError("Too many steps. Split this video into shorter clips.")
    steps.sort(key=lambda s: sources[s["source"]]["start"])
    return {
        "title": title[:120],
        "duration": duration,
        "ingredients": items if items is not None else ingredients(segments),
        "steps": steps,
        "sources": sources,
        "method": method,
        "transcript": segments,
    }
