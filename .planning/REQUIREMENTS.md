# Requirements: AllCode

**Defined:** 2026-12-18
**Core Value:** Claude istemcilerine yerel, güvenilir ve sağlayıcı seçilebilir
bir Anthropic Messages uyumluluk katmanı sunmak.

## v1 Requirements

### Foundation

- [x] **FOUND-01**: Proje Python 3.11+ için paketlenir; FastAPI, Uvicorn, httpx,
  PyJWT/cryptography bağımlılıkları ve `gw` konsol komutu tanımlıdır.
- [x] **FOUND-02**: MIT lisansı, `.gitignore` ve token içermeyen
  `config.example.toml` vardır; token/config dosyaları Git tarafından izlenmez.
- [x] **FOUND-03**: Yapılandırma TOML dosyasından okunur; ortam değişkenleri
  ile geçersiz kılınabilir ve yapılandırma değişiklikleri restart olmadan
  sonraki isteklerde etkin olur.

### OAuth and credentials

- [x] **OAUTH-01**: Her kurulum için kalıcı, opak bir `urn:uuid:` host kimliği
  üretilir ve yeniden başlatmalarda aynı değer kullanılır.
- [x] **OAUTH-02**: İlk girişte `dynamic_agent_client`, `agent_name_hint` ve
  `ext_agent_host_id` ile yetkilendirme başlatılır; callback'ten gelen
  `oaiapp_...` istemci kimliği saklanır ve sonraki girişlerde yeniden kullanılır.
- [x] **OAUTH-03**: `127.0.0.1:<port>/callback` üzerinde dinlenir; her denemede
  taze state, nonce ve S256 PKCE değerleri üretilir ve doğrulanır.
- [x] **OAUTH-04**: İstenen kapsamlar `openid profile email offline_access
  resource.invoke chatgpt.tokens.use.direct`, kaynak
  `https://api.openai.com/v1` olur.
- [x] **OAUTH-05**: ID token imzası JWKS ile; issuer, audience, süre ve nonce
  doğrulanır; verilen kapsamlar kontrol edilir.
- [x] **OAUTH-06**: Token'lar atomik ve yalnızca sahibinin okuyabildiği
  dosyalara yazılır; hiçbir token loglanmaz veya URL'ye konmaz.
- [x] **OAUTH-07**: Süresi dolmak üzere olan erişim token'ı refresh token ile
  yenilenir; rotasyonlu yeni refresh token atomik olarak kaydedilir ve
  eşzamanlı yenilemeler kilit ile sıralanır.
- [x] **OAUTH-08**: OAuth uç noktaları yapılandırılabilir; başlangıçta resmi
  OIDC keşif belgesiyle karşılaştırılır ve uyuşmazlık/erişilememe durumu
  kullanıcıya açık biçimde raporlanır.

### Tool format

- [x] **TOOL-01**: `tests/test_function_tools.py` ve
  `scripts/probe_tool_format.py` aynı function tool'u top-level ve namespace
  biçimlerinde gönderir; SSE olaylarını ve hataları kaydeder.
- [ ] **TOOL-02**: Probe, function_call → function_call_output → final answer
  geri dönüş zincirini her iki biçim için dener ve sonucu raporlar.
- [ ] **TOOL-03**: Ana çevirmen, resmi doküman ve canlı probe kanıtına göre
  seçilen çalışan biçimi kullanır; biçim yapılandırılabilir kalır.
- [x] **TOOL-04**: Tekil ve çok adımlı tool akışları çevrimdışı fixture
  testleriyle doğrulanır; canlı sonuç yoksa doğrulanmış sayılmaz.

### Protocol translation

- [x] **TRANS-01**: Giden her OpenAI Responses isteğinde `store: false` ve
  `stream: true` zorunlu olarak bulunur.
- [x] **TRANS-02**: `temperature`, `top_p`, `top_k`, `max_tokens` gibi
  desteklenmeyen alanlar giden istekten temizlenir.
- [x] **TRANS-03**: Sistem mesajları, user/assistant metinleri, resim blokları
  ve geçmiş mesajlar Responses `input`/`instructions` biçimine çevrilir.
- [x] **TRANS-04**: Anthropic `tool_use` / `tool_result` blokları Responses
  `function_call` / `function_call_output` öğeleriyle iki yönlü eşlenir.
- [x] **TRANS-05**: Responses SSE olayları geçerli Anthropic SSE dizisine
  çevrilir: metin deltaları, tool_use blokları, gerekli start/stop olayları,
  `message_delta` ve `message_stop`.
- [x] **TRANS-06**: `stream: false` gelen Anthropic isteği de yukarı akıştan
  akışlı alınır ve tek bir geçerli Messages API JSON yanıtına toplanır.
- [x] **TRANS-07**: Upstream hataları ve yarım kalan akışlar anlamlı Anthropic
  hata zarflarına dönüştürülür; sessiz başarı dönülmez.

### Providers and routing

- [x] **ROUTE-01**: `providers/base.py`, `providers/openai_oauth.py` ve
  `providers/deepseek.py` ortak bir adaptör arayüzü sunar.
- [x] **ROUTE-02**: `deepseek/` öneki modeli DeepSeek'e, `openai/` öneki
  OpenAI'ya yönlendirir; öneksiz istek `default_provider` ayarına gider.
- [x] **ROUTE-03**: DeepSeek istekleri
  `https://api.deepseek.com/anthropic/v1/messages` adresine SSE passthrough
  ile gider; `DEEPSEEK_BASE_URL` ve `DEEPSEEK_API_KEY` desteklenir.
- [x] **ROUTE-04**: Claude model eşlemeleri sağlayıcı başına TOML'dan
  yapılandırılır: `claude-opus*` → `deepseek-v4-pro`,
  `claude-sonnet*`/`claude-haiku*` → `deepseek-flash`.
- [x] **ROUTE-05**: `GET /v1/models` iki sağlayıcının gateway'ce sunulan
  modellerini önekli döndürür; ilk girdi aktif varsayılan sağlayıcının tam,
  Claude istemcilerince keşfedilebilir yönlendirme kimliğidir.
- [x] **ROUTE-06**: DeepSeek'in desteklemediği bloklar için isteğe bağlı
  temizleme veya açık 400 hatası uygulanır; desteklenen `document` blokları
  engellenmez.

### Desktop and CLI

- [x] **DESK-01**: `POST /v1/messages` SSE streaming ve tool use desteğiyle
  Claude Desktop Gateway tarafından kullanılabilir.
- [x] **DESK-02**: Anahtar hem `Authorization: Bearer` hem `x-api-key` ile
  kabul edilir; bilinmeyen `anthropic-version`/`anthropic-beta` başlıkları
  400'e yol açmadan güvenle işlenir.
- [x] **DESK-03**: Kısa, araçsız Test connection isteği 200 OK ve geçerli
  Messages API JSON veya SSE yanıtı döndürür.
- [x] **DESK-04**: README, Desktop Developer Mode, Gateway, `/v1`'siz Base URL,
  static API key, Bearer/x-api-key ve yeniden başlatma adımlarını anlatır.
- [x] **CLI-01**: `gw login openai`, `gw serve` ve `gw [--openai|--deepseek]
  [claude args...]` komutları `[project.scripts]` ile sağlanır.
- [x] **CLI-02**: Sarmalayıcı gateway çalışmıyorsa güvenli biçimde arka planda
  başlatır veya net hata verir; hazır olduğunu doğrular.
- [x] **CLI-03**: Sarmalayıcı `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` ve
  `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1` değişkenlerini yalnızca alt
  sürece ekler; orijinal `claude` binary'sini değiştirmez.
- [x] **CLI-04**: `--openai` ve `--deepseek` oturumları sağlayıcı önekli model
  ortamıyla aynı anda çakışmadan çalışabilir; diğer argümanlar korunur.
- [x] **DOC-01**: README lisansı, yerel/bireysel kullanım kapsamını, resmi
  Anthropic desteği olmadığını ve binary'nin repoda bulunmadığını açıkça yazar.
- [x] **DOC-02**: README Claude Code ortam değişkenleri örneğini ve resmi
  kaynak bağlantılarını içerir.

## v2 Requirements

- Çoklu kullanıcı/hesap seçici, uzak dağıtım ve merkezi yönetim.
- Gelişmiş MCP tool search ve sunucu taraflı Anthropic tool türleri.

## Out of Scope

| Feature | Reason |
|---------|--------|
| Barındırılan çok kullanıcılı gateway | Yerel, tek kullanıcılı güvenlik modeli |
| Claude Code binary dağıtımı | Kullanıcının sistemindeki orijinal binary kullanılır |
| ChatGPT web arka uçları | Yalnızca resmi OAuth + Responses API yolu |
| TLS sertifika yönetimi | Loopback dışı erişim için ayrı ters vekil gerekir |

## Traceability

| Requirement | Phase | Status |
|-------------|-------|--------|
| FOUND-01..03, OAUTH-01..08 | Phase 1 | Complete |
| TOOL-01, TOOL-04 | Phase 2 | Complete (offline) |
| TOOL-02, TOOL-03 | Phase 2 | In progress — canlı OAuth probe bekliyor |
| TRANS-01..07 | Phase 3 | Complete |
| ROUTE-01..06 | Phase 4 | Complete |
| DESK-01..04, CLI-01..04, DOC-01..02 | Phase 5 | Complete |

**Coverage:**
- v1 requirements: 38 total
- Mapped to phases: 38
- Unmapped: 0

---
*Requirements defined: 2026-12-18*
*Last updated: 2026-12-18 after implementation and offline verification;
TOOL-02/TOOL-03 wait for an interactive OpenAI OAuth live probe.*
