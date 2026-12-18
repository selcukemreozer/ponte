# Resmi kaynak doğrulaması

**Doğrulama tarihi:** 2026-12-18

Aşağıdaki değerler bu tarihte resmi OpenAI OIDC keşif belgesinden ve resmi
OpenAI / Anthropic / DeepSeek geliştirici dokümanlarından kontrol edilmiştir.
Uç noktalar `config.example.toml` içinde yapılandırılabilir; gateway açılırken
OIDC belgesiyle karşılaştırır.

## OpenAI OAuth (Sign in with ChatGPT, yerel/açık kaynak akışı)

`https://auth.openai.com/.well-known/openid-configuration` yanıtı:

- `issuer`: `https://auth.openai.com`
- `authorization_endpoint`: `https://auth.openai.com/api/accounts/authorize`
- `token_endpoint`: `https://auth.openai.com/api/accounts/oauth/token`
- `revocation_endpoint`: `https://auth.openai.com/api/accounts/oauth/revoke`
- `jwks_uri`: `https://auth.openai.com/.well-known/jwks.json`

Akış gereksinimleri:

- İlk kayıt: `client_id=dynamic_agent_client`, `agent_name_hint`,
  kalıcı `ext_agent_host_id`, loopback callback ve S256 PKCE.
- Kapsamlar: `openid profile email offline_access resource.invoke
  chatgpt.tokens.use.direct`; `resource=https://api.openai.com/v1`.
- Callback'in döndürdüğü issued `client_id` token exchange'ten önce saklanır.
- ID token JWKS ile imza, issuer, audience, süre ve nonce açısından doğrulanır.
- Erişim token'ı yaklaşınca refresh token kullanılır; yeni refresh token
  rotasyonlu olarak atomik kaydedilir.

Kaynaklar:

- [Sign in with ChatGPT — Overview](https://developers.openai.com/siwc/token-sharing-open-source/)
- [Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Accounts and sessions / refreshing tokens](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
- [Models and inference](https://developers.openai.com/siwc/token-sharing-open-source/models-and-inference)
- [Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [Token reference](https://developers.openai.com/siwc/token-sharing-open-source/token-reference)
- [Errors and recovery](https://developers.openai.com/siwc/token-sharing-open-source/errors-and-recovery)
- [Sign in with ChatGPT cookbook](https://developers.openai.com/cookbook/articles/sign-in-with-chatgpt)

ChatGPT plan rotası için zorunlu alanlar: `store: false`, `stream: true`,
`input` dizisi. Üst düzey `tools` içinde function/custom tool'lar namespace
veya `additional_tools` girdisiyle verilir. `temperature`, `top_p`,
`max_output_tokens` ve `metadata` gibi alanlar desteklenmez; çevirmen bunları
göndermez.

**Canlı gözlem (2026-12-18):** Bu belge function/custom tool'ları namespace
veya `additional_tools` içinde listeliyor. `gpt-6.3-astra` ile yapılan canlı
probe'da aynı function tool doğrudan top-level biçimde de HTTP 200 döndürdü.
Kanıtlar ve ayrıntılar
[`docs/tool-format-verification.md`](tool-format-verification.md) içindedir.

## OpenAI Responses / function calling

- [Create a model response](https://developers.openai.com/api/reference/resources/responses/methods/create)
- [Function calling — namespaces](https://developers.openai.com/api/docs/guides/function-calling)
- [Tool search — namespaces](https://developers.openai.com/api/docs/guides/tools-tool-search)

Namespace function call'ları `namespace` alanı taşır. Function geri dönüşü
`type: "function_call_output"`, `call_id` ve `output` içerir. Metin veya
parçalı içerik dizisi kabul edilir; Ponte metin ve resim bloklarını destekler.

## Claude Code gateway uyumluluğu

- [LLM gateway protocol](https://code.claude.com/docs/en/llm-gateway-protocol)
- [Model configuration](https://code.claude.com/docs/en/model-config)
- [Other LLM gateways](https://code.claude.com/docs/en/llm-gateway)

Bulgular:

- `GET /v1/models?limit=1000` yanıtında `data[].id` ve isteğe bağlı
  `display_name`/`description` okunur.
- Claude Code yalnızca kimliği `claude` veya `anthropic` **içeren** modelleri
  keşif listesine ekler. Ponte bu nedenle varsayılan sağlayıcı için öneksiz
  Claude ailesi kimlikleri (`claude-sonnet-5-5`), diğer sağlayıcı için önekli
  kimliği (`deepseek/claude-sonnet-5-5`) döndürür.
- Keşif için `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1` gerekir.
- Gateway, streaming yanıtta `message_start` ... `message_stop` tam olay
  dizisini göndermelidir.

## Claude Desktop Third-Party Inference Gateway

- [Deploy Claude Desktop on 3P with an LLM gateway](https://claude.com/docs/third-party/claude-desktop/gateway)
- [Gateway configuration keys](https://claude.com/docs/third-party/claude-desktop/configuration)

Bulgular:

- Base URL `/v1` olmadan girilir; uygulama `/v1/messages` ekler.
- Static API key ile gateway auth scheme `Bearer` (varsayılan) veya
  `x-api-key` seçilebilir.
- `GET /v1/models` keşfi kimliği tanınabilir Claude modeli olan girdileri
  gösterir; `anthropic_family_tier`, `is_family_default`, `display_name` ve
  `description` isteğe bağlı alanlardır.
- Desktop, keşfedilen kimlikte `openai`, `deepseek`, `gpt` gibi başka bir
  sağlayıcının adı geçmesini de reddeder. Bu yüzden varsayılan sağlayıcının
  native modelleri öneksiz `claude-gateway-...` alias'larıyla sunulur
  (`claude-gateway-6.3-astra` → `gpt-6.3-astra`).
- Desktop, loopback dışındaki adreslerde düz HTTP'yi kabul etmez; HTTPS
  zorunludur. Ponte yalnızca loopback'te düz HTTP sunar.
- Gateway ayarları açılışta okunur; değişiklikten sonra uygulamayı tamamen
  yeniden başlatmak gerekir.

## DeepSeek Anthropic uyumlu API

- [Using the Anthropic API](https://api-docs.deepseek.com/guides/anthropic_api/)
- [Messages API](https://api-docs.deepseek.com/api/create-message/)

Bulgular:

- Anthropic-uyumlu base URL: `https://api.deepseek.com/anthropic`.
- Mesaj yolu: `POST /anthropic/v1/messages`; SDK base URL'inin sonuna
  `/v1/messages` eklenir.
- Modeller: `deepseek-flash`, `deepseek-v4-pro`.
- Claude eşlemesi: `claude-opus*` → `deepseek-v4-pro`; diğer `claude*` →
  `deepseek-flash`.
- `x-api-key` veya `Authorization: Bearer`; `anthropic-version` ve
  `anthropic-beta` bu API için genellikle yok sayılır.
- Bu tarihteki belgeye göre `document` blokları user mesajında `text`/`file`
  kaynağıyla desteklenir. Bu nedenle Ponte bunları silmez; desteklenmeyen
  `redacted_thinking`, `search_result`, MCP tool blokları vb. için açık 400
  hatası döndürür.
- SSE normalde `message_start` ile başlar ve `message_stop` ile biter;
  `[DONE]` gönderilmez. Ponte gelen SSE baytlarını değiştirmeden iletir.
