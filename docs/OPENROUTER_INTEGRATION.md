# OpenRouter integration

Family Health Hub supports OpenRouter through its OpenAI-compatible chat endpoint:

`https://openrouter.ai/api/v1`

Open **Settings → AI Providers & Models → Add AI Provider → OpenRouter**. Save the
OpenRouter key first in **API Keys**, select it for the provider, and then choose a
model from the live free-model catalog. The catalog is loaded from OpenRouter’s
`/api/v1/models` endpoint and keeps only models whose published pricing is zero and
whose output supports text. Refreshing the selector re-reads availability.

When OpenRouter exposes reasoning metadata for a model, the provider form adapts
the reasoning selector to the model’s supported efforts. Selected efforts are sent
as OpenRouter’s `reasoning.effort` request field; `Default / model decides` leaves
the choice to OpenRouter.

Free-model availability, rate limits, and context limits are controlled by
OpenRouter and can change without an application update.
