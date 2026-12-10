# Skills

Each file here adds abilities to Aicha. A skill is a Python file with a `setup(aicha)` function:

```python
import re
import aicha as core          # the main module: helpers such as core.out(), core.AskBrain, core.Pending

def setup(aicha):
    def rules(text, t):        # t = lower-cased text. Return a reply, a core.Pending (asks yes/no), or None
        if re.fullmatch(r"flip a coin", t):
            import random
            return random.choice(["Heads.", "Tails."])
        return None

    aicha.rule(rules)                      # early=True runs before the built-in rules
    aicha.tool("flip_coin", "Flip a coin.", lambda: "Heads.", {})   # a tool the brain can call
    aicha.watch(lambda: None, every=60)   # optional background check; return text to speak it
    aicha.brief("coin", lambda: None)     # optional line for the daily briefing
```

Rules should only match short, clear commands. Anything else is better left to the brain.
Anything that sends, deletes or shuts down should return `core.Pending("question?", run=...)` so the user confirms first.
