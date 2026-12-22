"""Validate trusted reference data and evaluate answers without running dataset code."""
import re
import unicodedata

FIELDS = {"context_lines", "context_line", "fact", "question", "accepted_answers"}
ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")


def normalized(value):
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split()).rstrip(".。!")


def integer(value):
    value = unicodedata.normalize("NFKC", value.strip())
    if not re.fullmatch(r"[+-]?[0-9]{1,32}", value):
        return None
    return int(value)


RULES = {"normalized": normalized, "exact": str.strip, "integer": integer}


def answer_matches(content, choices, rule="normalized"):
    if not isinstance(content, str):
        return False
    transform = RULES[rule]
    result = transform(content)
    return result is not None and result != "" and any(transform(x) == result for x in choices)


def validate_question(prompt, *, bank):
    required = FIELDS | ({"id"} if bank else set())
    if (not isinstance(prompt, dict) or not required <= set(prompt) or set(prompt) - required - {"rule"}
            or type(prompt["context_lines"]) is not int or not 0 <= prompt["context_lines"] <= 4096
            or not isinstance(prompt["accepted_answers"], list) or not prompt["accepted_answers"]
            or not all(isinstance(x, str) and x.strip() for x in
                       [prompt["context_line"], prompt["fact"], prompt["question"], *prompt["accepted_answers"]])
            or re.search(r"[{}]", prompt["context_line"].replace("{number}", ""))):
        raise ValueError("Invalid reference dataset")
    rule = prompt.get("rule", "normalized")
    if (not isinstance(rule, str) or rule not in RULES
            or any(RULES[rule](value) in (None, "") for value in prompt["accepted_answers"])):
        raise ValueError("Invalid reference rule or answer")


def validate(data):
    if not isinstance(data, dict):
        raise ValueError("Invalid reference dataset")
    if "questions" not in data:
        validate_question(data, bank=False)
    else:
        bank = data["questions"]
        if set(data) != {"questions"} or not isinstance(bank, list) or not 1 <= len(bank) <= 32:
            raise ValueError("Expected 1 to 32 reference questions")
        ids = set()
        for row in bank:
            validate_question(row, bank=True)
            name = row["id"]
            if not isinstance(name, str) or not ID.fullmatch(name) or name in ids:
                raise ValueError("Invalid or duplicate question ID")
            ids.add(name)
    return data


def questions(data):
    return data["questions"] if "questions" in data else [data]


def payload(profile, prompt, scope="write"):
    lines = [prompt["context_line"].format(number=i + 1) for i in range(prompt["context_lines"])]
    # Separate cache keys at the first token block. Keep the original single-question input intact.
    if scope != "write" or "id" in prompt:
        lines.insert(0, f"[{scope}/{prompt.get('id', 'single')}]")
    return {
        "model": profile["model"],
        "messages": [{"role": "user", "content": "\n".join(lines + [prompt["fact"], prompt["question"]])}],
        "temperature": 0,
        "max_tokens": profile["max_answer_tokens"],
        "stream": False,
    }


def score(reply, question):
    choices = reply.get("choices") if isinstance(reply, dict) else None
    if (not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict)
            or not isinstance(choices[0].get("message"), dict)):
        raise ValueError("Expected exactly one model response")
    choice = choices[0]
    if choice.get("finish_reason") == "length":
        raise ValueError("Model reached the response token limit")
    answer = choice["message"].get("content")
    if isinstance(answer, str) and "</think>" in answer:
        answer = answer.rsplit("</think>", 1)[1].strip()
    return answer_matches(answer, question["accepted_answers"], question.get("rule", "normalized"))
