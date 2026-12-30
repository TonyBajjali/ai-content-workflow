"""
A stand-in for a language model. It calls no model and no network.

It answers like a model API: a text that should contain JSON, but may not. The answer depends only
on the request, so every run can be repeated. The test modes produce typical model failures.
"""
import json

from .content import WORDS_PER_SECOND, Brief, seconds_for, words

MODEL = "mock-writer-1"

OPENINGS = {
    "warm": ["Come closer, because this small town has a story to share.",
             "Some stories wait quietly until somebody asks about them.",
             "Every old building keeps a few memories by the door."],
    "neutral": ["This is a short story from the town museum.",
                "The museum's collection includes this story.",
                "Here is what the museum's records describe."],
    "playful": ["Psst! Want to hear something wonderfully odd?",
                "Ready for a story with a twist in its tail?",
                "Hold on to your hat, this one is a treat!"],
}
CLOSINGS = {
    "warm": ["Visit us, and see what else has been waiting for you.",
             "Now the story belongs to you as well.",
             "Thank you for keeping it alive with us."],
    "neutral": ["The exhibit is on display in the main hall.",
                "Visitors can see the exhibit during opening hours.",
                "The full record is available in the reading room."],
    "playful": ["Come and see it, and do bring your questions!",
                "What would you have done? Come and tell us!",
                "Go on, ask our guides about it. They love it!"],
}
FILLERS = ["Take a moment to picture the scene.",
           "It is easy to imagine the talk in the market square.",
           "Details like these make a town feel alive.",
           "Look closely, and you may notice something new.",
           "People still like to tell this part.",
           "It says a lot about the people who lived here.",
           "Not everyone agreed about it at the time.",
           "That is where the story becomes interesting.",
           "You can almost hear the footsteps on the stones.",
           "Small moments like this are easy to forget.",
           "Somebody cared enough to write it down."]
SHOTS = ["Slow pan across", "Close view of", "Wide view of", "Illustration of"]


def sentence(fact):
    fact = fact[0].upper() + fact[1:]
    return fact if fact[-1] in ".!?" else fact + "."


def outline(brief, **_):
    return {"title": brief.title,
            "beats": [{"heading": "Opening", "fact": None},
                      *({"heading": f"Part {chr(64 + i)}", "fact": i} for i in range(1, len(brief.facts) + 1)),
                      {"heading": "Closing", "fact": None}]}


def script(brief, note, variant, invent):
    note = note.lower()
    tone = next((t for t in OPENINGS if t in note), brief.tone)
    share = 0.7 if "short" in note else 0.9
    opening = OPENINGS[tone][variant % 3]
    closing = CLOSINGS[tone][variant % 3]
    texts = [sentence(f) for f in brief.facts]
    room = brief.target_seconds * WORDS_PER_SECOND * share
    count = len(words(" ".join([opening, closing, *texts])))
    for i in range(len(FILLERS)):
        filler = FILLERS[(i + variant * 3) % len(FILLERS)]
        if count + len(words(filler)) <= room:
            texts[i % len(texts)] += " " + filler
            count += len(words(filler))
    if invent:
        texts[0] += " Exactly 98765 people came to watch."
    return {"paragraphs": [{"text": opening, "facts": []},
                           *({"text": t, "facts": [i]} for i, t in enumerate(texts, 1)),
                           {"text": closing, "facts": []}]}


def scenes(previous):
    paragraphs = previous["script"]["paragraphs"]
    last = len(paragraphs)
    result = []
    for i, p in enumerate(paragraphs, 1):
        if i == 1:
            visual = "The museum entrance in the morning, with the title on screen"
        elif i == last:
            visual = "The museum door from outside, with the closing credits"
        else:
            subject = " ".join(p["text"].split(". ")[0].rstrip(".!?").split()[:14])
            visual = f"{SHOTS[i % 4]} the exhibit: {subject}"
        result.append({"paragraph": i, "seconds": seconds_for(p["text"]), "visual": visual})
    return {"scenes": result}


def generate(request):
    """Returns (HTTP status, response body)."""
    brief = Brief.model_validate(request["brief"])
    stage, attempt, rewrite = request["stage"], request["attempt"], request["rewrite"]
    mode = brief.test_mode
    if mode == "unavailable_once" and stage == "outline" and attempt == 1:
        return 503, {"error": "The model is overloaded (simulated)"}

    if stage == "outline":
        content = outline(brief)
    elif stage == "script":
        invent = mode == "invented_fact_always" or (mode == "invented_fact_once" and rewrite == 0)
        content = script(brief, request["revision_note"], request["variant"], invent)
    else:
        content = scenes(request["previous"])
    text = json.dumps(content, ensure_ascii=False)

    if stage == "script" and (mode == "malformed_always" or (mode == "malformed_once" and attempt == 1)):
        text = "Sure! Here is your script:\n" + text[:len(text) // 2]
    return 200, {"model": MODEL, "mock": True, "text": text}
