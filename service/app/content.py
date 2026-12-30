"""Rules for briefs, AI output and quality. Pure functions without side effects."""
import hashlib
import json
import re

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

WORDS_PER_SECOND = 2.5
MIN_LENGTH, MAX_LENGTH = 0.6, 1.15  # Allowed share of the target length
AUDIENCES = ("families", "adults", "school groups")
TONES = ("warm", "neutral", "playful")
LENGTHS = (30, 45, 60)
STAGES = ("outline", "script", "scenes")
TEST_MODES = {
    "none": "No simulated problem",
    "malformed_once": "AI returns broken output once",
    "malformed_always": "AI always returns broken output",
    "unavailable_once": "AI is unavailable once",
    "invented_fact_once": "AI invents a number once",
    "invented_fact_always": "AI always invents a number",
}
HOUSE_BANNED = ("guaranteed", "shocking", "miracle", "you won't believe")


def words(text):
    return re.findall(r"[\w'’-]+", text)


def numbers(text):
    return set(re.findall(r"\d+(?:[.,]\d+)*", text))


def contains_term(text, term):
    return re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.IGNORECASE) is not None


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    @field_validator("*")
    @classmethod
    def no_control_characters(cls, value):
        if isinstance(value, str) and re.search(r"[\x00-\x08\x0b-\x1f\x7f]", value):
            raise ValueError("contains control characters")
        return value


class Brief(Strict):
    title: str = Field(min_length=5, max_length=80)
    audience: str
    tone: str
    target_seconds: int
    facts: list[str] = Field(min_length=3, max_length=8)
    avoid: list[str] = Field(default_factory=list, max_length=10)
    test_mode: str = "none"

    @field_validator("facts")
    @classmethod
    def check_facts(cls, facts):
        facts = [" ".join(f.split()) for f in facts]
        if any(not 10 <= len(f) <= 200 for f in facts):
            raise ValueError("each fact needs 10 to 200 characters")
        if len({f.lower() for f in facts}) != len(facts):
            raise ValueError("the same fact appears twice")
        return facts

    @field_validator("avoid")
    @classmethod
    def check_avoid(cls, terms):
        if any(not 2 <= len(t.strip()) <= 40 for t in terms):
            raise ValueError("each term to avoid needs 2 to 40 characters")
        return sorted({t.strip().lower() for t in terms})

    @model_validator(mode="after")
    def check_whole(self):
        for value, allowed, name in ((self.audience, AUDIENCES, "audience"), (self.tone, TONES, "tone"),
                                     (self.target_seconds, LENGTHS, "target length"),
                                     (self.test_mode, TEST_MODES, "test mode")):
            if value not in allowed:
                raise ValueError(f"unknown {name}")
        room = int(self.target_seconds * WORDS_PER_SECOND * 0.75)
        used = sum(len(words(f)) for f in self.facts)
        if used > room:
            raise ValueError(f"the facts have {used} words, but {self.target_seconds} seconds "
                             f"leave room for {room}")
        for term in (*self.avoid, *HOUSE_BANNED):
            if any(contains_term(t, term) for t in (self.title, *self.facts)):
                raise ValueError(f'the title or a fact contains the banned term "{term}"')
        return self


class Beat(Strict):
    heading: str = Field(min_length=1, max_length=80)
    fact: int | None


class Outline(Strict):
    title: str = Field(min_length=5, max_length=80)
    beats: list[Beat] = Field(min_length=3, max_length=12)


class Paragraph(Strict):
    text: str = Field(min_length=1, max_length=1200)
    facts: list[int] = Field(max_length=8)


class Script(Strict):
    paragraphs: list[Paragraph] = Field(min_length=3, max_length=12)


class Scene(Strict):
    paragraph: int = Field(ge=1)
    seconds: float = Field(gt=0, le=60)
    visual: str = Field(min_length=5, max_length=240)


class Scenes(Strict):
    scenes: list[Scene] = Field(min_length=3, max_length=12)


SCHEMAS = {"outline": Outline, "script": Script, "scenes": Scenes}


def readable_errors(error: ValidationError):
    """Short messages without echoing the input."""
    result = []
    for e in error.errors():
        where = ".".join(str(p) for p in e["loc"])
        message = e["msg"].removeprefix("Value error, ")
        result.append(f"{where}: {message}" if where else message)
    return result


def parse_brief(data):
    """Returns (brief, errors)."""
    try:
        return Brief.model_validate(data), []
    except ValidationError as e:
        return None, readable_errors(e)


def parse_ai_output(stage, text):
    """Returns (content, error). AI output is untrusted: it must be JSON of the exact expected shape."""
    if len(text) > 50_000:
        return None, "Output is too long"
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        return None, "Output is not valid JSON"
    try:
        return SCHEMAS[stage].model_validate(data).model_dump(), None
    except ValidationError as e:
        return None, "Output has the wrong structure: " + "; ".join(readable_errors(e)[:3])


def sha256(data):
    text = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()


def brief_key(brief: Brief):
    """The same brief gets the same key, whatever its spacing or upper and lower case."""
    data = brief.model_dump()
    data["title"] = " ".join(data["title"].lower().split())
    data["facts"] = [f.lower() for f in data["facts"]]
    return sha256(data)


def seconds_for(text):
    return round(max(1.0, len(words(text)) / WORDS_PER_SECOND), 1)


def edited(content, title, texts):
    """A copy of the content with new wording. Scene times follow the new text."""
    if len(texts) != len(content["paragraphs"]):
        raise ValueError("The number of paragraphs cannot change")
    paragraphs = [{"text": " ".join(t.split()), "facts": p["facts"]}
                  for t, p in zip(texts, content["paragraphs"])]
    Script.model_validate({"paragraphs": paragraphs})
    title = Outline.model_validate({"title": title, "beats": [{"heading": "x", "fact": None}] * 3}).title
    scenes = [{**s, "seconds": seconds_for(paragraphs[s["paragraph"] - 1]["text"])}
              for s in content["scenes"]]
    return {"title": title, "paragraphs": paragraphs, "scenes": scenes}


def quality_checks(brief: Brief, content):
    """The checks that every version must pass before it can be approved."""
    texts = [p["text"] for p in content["paragraphs"]]
    everything = " ".join([content["title"], *texts, *(s["visual"] for s in content["scenes"])])
    checks = []

    def add(name, problem):
        checks.append({"name": name, "passed": not problem, "detail": problem or "OK"})

    length = sum(len(words(t)) for t in texts) / WORDS_PER_SECOND
    low, high = brief.target_seconds * MIN_LENGTH, brief.target_seconds * MAX_LENGTH
    add("Length fits the target", "" if low <= length <= high else
        f"About {length:.0f} seconds; allowed are {low:.0f} to {high:.0f}")

    known = range(1, len(brief.facts) + 1)
    used = {f for p in content["paragraphs"] for f in p["facts"]}
    missing = [str(f) for f in known if f not in used]
    unknown = [str(f) for f in sorted(used) if f not in known]
    add("Uses every fact", f"Missing fact {', '.join(missing)}" if missing else
        f"Refers to unknown fact {', '.join(unknown)}" if unknown else "")

    allowed = numbers(" ".join([brief.title, *brief.facts]))
    invented = sorted(numbers(everything) - allowed)
    add("No invented numbers", f"Not in the brief: {', '.join(invented)}" if invented else "")

    banned = [t for t in (*HOUSE_BANNED, *brief.avoid) if contains_term(everything, t)]
    add("No banned terms", f"Found: {', '.join(banned)}" if banned else "")

    order = [s["paragraph"] for s in content["scenes"]]
    add("One scene for each paragraph", "" if order == list(range(1, len(texts) + 1)) else
        "Scenes and paragraphs do not match")

    shown = sum(s["seconds"] for s in content["scenes"])
    add("Scene times match the narration", "" if abs(shown - length) <= max(3, length * 0.15) else
        f"Scenes last {shown:.0f} seconds, narration about {length:.0f}")
    return checks
