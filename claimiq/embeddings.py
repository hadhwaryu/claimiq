"""Compare keyword matching with vector similarity on synthetic policy snippets."""

import json
import math
import os
import unicodedata

from dotenv import load_dotenv
from openai import APIStatusError, OpenAI, OpenAIError

SECTIONS = [
    "Section 1. Collision coverage applies to physical impact involving an insured auto.",
    "Section 2. Theft is covered only if comprehensive coverage appears on the declarations.",
    "Section 3. A repair estimate and customer statement are required for collision review.",
    "Section 4. Deductibles are subtracted from estimated repair amounts.",
]
QUERY = "Does my plan help after I backed into a wall?"


def cosine(left, right):
    return sum(a * b for a, b in zip(left, right, strict=True)) / (math.hypot(*left) * math.hypot(*right))


def words(text):
    # Runs of Unicode letters (str.isalpha) after lowercasing and NFC. Combining marks
    # that NFC cannot compose stay with the preceding letter; anything else splits.
    found, run = set(), ""
    for char in unicodedata.normalize("NFC", text.lower()):
        if char.isalpha() or (run and unicodedata.category(char).startswith("M")):
            run += char
        else:
            found.add(run)
            run = ""
    found.add(run)
    found.discard("")
    return found


def main():
    load_dotenv()
    try:
        with OpenAI(timeout=20, max_retries=0) as client:
            result = client.embeddings.create(
                model=os.environ.get("CLAIMIQ_EMBEDDING_MODEL", "text-embedding-3-small"),
                input=[QUERY, *SECTIONS],
            )
    except APIStatusError as exc:
        raise SystemExit(f"OpenAI returned HTTP {exc.status_code}. Check credentials and model access.") from None
    except OpenAIError:
        raise SystemExit("OpenAI service unavailable. Check credentials and network connectivity.") from None
    vectors = [item.embedding for item in sorted(result.data, key=lambda item: item.index)]
    semantic = [(cosine(vectors[0], vector), text) for vector, text in zip(vectors[1:], SECTIONS, strict=True)]
    keyword = [(len(words(QUERY) & words(text)), text) for text in SECTIONS]
    print(json.dumps({
        "query": QUERY, "embedding_model": result.model, "tokens": result.usage.total_tokens,
        "keyword": sorted(keyword, reverse=True), "semantic": sorted(semantic, reverse=True),
    }, indent=2))


if __name__ == "__main__":
    main()
