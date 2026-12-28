# Prep bank file format (one JSON file per interview round)

Plain text only inside strings: no markdown, no HTML, no asterisks, no backticks. Use "\n" for line breaks.
Short sentences. Write everything in your own words; never copy sentences from a source.
Every URL must be one you actually saw in a search result or fetched page (LeetCode links may be built from a
problem slug you confirmed on a public list). Never invent a URL. If unsure, leave "url" as "".

{
  "id": "<round id given in your brief>",
  "title": "<round name>",
  "format": {
    "what": "2-4 sentences: what happens in this round today",
    "length": "e.g. 45 minutes",
    "scored_on": ["what interviewers grade, 4-6 items"],
    "changed_2026": ["what is different in 2025-2026 vs before, 2-5 items, each with the company it applies to"]
  },
  "framework": [ {"step": "Clarify", "minutes": 3, "detail": "exactly what to do and say in this step"} ],
  "cheats": [ {"title": "card title", "body": "a quick-reference card: numbers, templates, rules of thumb"} ],
  "units": [
    {
      "id": "<round id>-01",              // two-digit running number, in the order he should study them
      "title": "unit title",
      "minutes": 45,                       // honest time for one sitting
      "learn": "the core idea in 4-10 short lines: when to use it, how to recognise it, the approach",
      "code": "optional: a short Python template or sketch, real runnable code, else empty string",
      "tasks": [
        {"id": "<unit id>-a", "text": "the problem / question / drill", "url": "", "level": "easy|medium|hard",
         "hint": "one line nudge", "answer": "model answer or solution outline, 3-12 short lines"}
      ]
    }
  ],
  "mistakes": ["common ways candidates fail this round, 6-10 items"],
  "sources": [ {"title": "", "url": ""} ]
}
