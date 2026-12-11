"""The two names that people read: the product and its chat assistant.

Real Answer AI is the research platform. Adda is the name under which every
model answers in the live chat, whichever model wrote the answer.

The names are also written in two other places, which a change must follow:
the newest system prompt seed file (safety/system_prompt.v<n>.md) and the
interface text of the frontend (src/lib/brand.ts in ai4dappl). A test fails
when the newest system prompt seed file does not name the assistant.
"""

PRODUCT_NAME = "Real Answer AI"
ASSISTANT_NAME = "Adda"

# The product name at the start of the name of a downloaded file.
FILE_NAME_PREFIX = "real-answer-ai"
