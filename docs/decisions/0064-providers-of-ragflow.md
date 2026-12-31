# 0064: The providers of RAGFlow, checked without their keys

- **Status:** accepted
- **Context:** The project owner wants the same choice of providers as in RAGFlow, which offers about 80. Nearly all follow the OpenAI format, so [0018](0018-model-providers-over-http.md) still fits. We have a key for only a few, so most cannot be tried for real. About half are small resellers that pass requests on to other companies.
- **Decision:** Add every provider that has answer, search or ranking models and that answered at its address on 31 December 2026. The 14 well-known ones stay first, and the other 61 follow by name. Their models are read from the provider, never from a list of ours, except where there is none (Perplexity).
- **Why:** One line of data for each provider covers most of them. Only a provider with other paths gets a class.
- **Rejected alternatives:**
  - **Only "Other OpenAI-compatible service":** works for the same providers, but people would have to find each address themselves.
  - **RAGFlow's own lists of models:** they are out of date as soon as a provider changes its models.
  - **Azure OpenAI, Amazon Bedrock and Replicate:** they have formats of their own. They are in the backlog.
  - **DaoXE, RAGcon and TokenHub:** they did not answer. **MWS and llmman** have no fixed address. "Other OpenAI-compatible service" covers them.
  - **Services that only read scans or speech:** RagItUp does not use such models.
- **Consequences:**
  - A provider that was never tried with a key can still differ. The test on the Models page shows it.
  - 13 providers show their models to everyone and Perplexity has no list, so a list does not prove the key. These get one more request, for an answer of one token.
  - Requests for vectors hold at most 10 texts, because the limits are not known. Adding many files takes more requests.
  - Being in the list is not a recommendation. The form says that questions and document text are sent to the provider.
