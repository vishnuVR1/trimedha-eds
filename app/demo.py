"""Canned replies so the whole flow runs without a model. The first draft contains one
deliberate CSS scoping mistake, so the check-and-repair loop has something to catch."""
import json

PLAN = {
    "decision": "new",
    "existing_block": "",
    "reason": "Demo reply: this fixed plan ignores your requirement and always proposes an accordion.",
    "name": "accordion",
    "variant": "",
    "summary": "A list of questions that open to show their answers.",
    "rows": [{
        "repeat": True,
        "cells": [
            {"label": "Question", "holds": "A short line of text", "required": True},
            {"label": "Answer", "holds": "Text, lists, links or images", "required": True},
        ],
    }],
    "criteria": ["Each question opens and closes with mouse and keyboard."],
    "assumptions": ["Several answers can be open at once.", "All answers start closed."],
}

JS = """export default function decorate(block) {
  [...block.children].forEach((row) => {
    const [question, answer] = row.children;
    if (!question?.textContent.trim()) {
      row.remove();
      return;
    }
    const details = document.createElement('details');
    details.className = 'accordion-item';
    const summary = document.createElement('summary');
    summary.className = 'accordion-question';
    summary.append(...question.childNodes);
    details.append(summary);
    if (answer) {
      answer.className = 'accordion-answer';
      details.append(answer);
    }
    row.replaceWith(details);
  });
}
"""

CSS = """.accordion .accordion-item {
  border-bottom: 1px solid var(--dark-color);
}

.accordion .accordion-question {
  padding: 16px 0;
  font-family: var(--heading-font-family);
  font-weight: 600;
  cursor: pointer;
}

.accordion .accordion-question p {
  display: inline;
}

.accordion .accordion-question:focus-visible {
  outline: 2px solid var(--link-color);
  outline-offset: 2px;
}

.accordion .accordion-answer {
  padding-bottom: 16px;
}
"""

HTML = """<div class="accordion">
  <div>
    <div>How long does delivery take?</div>
    <div><p>Most orders arrive in <strong>three to five days</strong>.</p></div>
  </div>
  <div>
    <div>Can I return an item?</div>
    <div>
      <p>Yes, within 30 days. You need:</p>
      <ul><li>The order number</li><li>The original packaging</li></ul>
    </div>
  </div>
  <div>
    <div>Do you ship outside India?</div>
    <div><p>Not yet. <a href="/contact">Ask us</a> about your country.</p></div>
  </div>
</div>
"""


def reply(task: str, attempt: int) -> str:
    if task == "plan":
        return json.dumps(PLAN)
    css = CSS if attempt > 1 else CSS.replace(".accordion .accordion-question p {", "summary p {")
    return f"=== js ===\n{JS}=== css ===\n{css}=== html ===\n{HTML}"
