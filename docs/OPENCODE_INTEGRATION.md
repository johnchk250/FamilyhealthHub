# OpenCode provider

Family Health Hub can route its existing AI pipeline through the OpenCode Zen OpenAI-compatible gateway.

## Setup

1. Open **Settings → AI Providers**.
2. Choose **Add AI Provider → OpenCode Free Models**.
3. Select a model from the live OpenCode free-model catalog. The selector refreshes from OpenCode when the template is opened or when you click **Refresh**.
4. Select a saved OpenCode Zen API key. The models are free/limited-time offerings, but the Zen gateway still requires authentication.
5. Test the provider and activate it.

The default endpoint is:

`https://opencode.ai/zen/v1`

Family Health Hub appends `/chat/completions` and sends the same OpenAI-compatible request used by Gemini, Groq, and other cloud providers. The app reads `https://opencode.ai/zen/v1/models` and keeps the currently available free entries (`big-pickle` and IDs ending in `-free`). OpenCode marks these free models as limited-time offerings, so availability and rate limits can change independently of the app. See the [official Zen model list](https://dev.opencode.ai/docs/zen/).

The provider is added automatically when an existing vault is initialized after upgrade. It is inactive by default, so activating it is an explicit choice and does not change the current AI provider.
