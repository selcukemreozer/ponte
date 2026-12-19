<p align="center">
  <img src="assets/ponte-logo.webp" alt="Ponte logosu" width="260">
</p>

<h1 align="center">Ponte</h1>

[English](README.md) | **Türkçe**

Ponte, Anthropic Messages API isteklerini kabul eden **yerel ve tek
kullanıcılı** bir AI gateway'idir. İsteği iki sağlayıcıdan birine iletir:

- **OpenAI OAuth (`openai/...`)**: "Sign in with ChatGPT" ile alınan token'ları
  kullanarak Responses API'ye (`POST /v1/responses`) çevirir.
- **DeepSeek (`deepseek/...`)**: DeepSeek'in Anthropic uyumlu
  `https://api.deepseek.com/anthropic` uç noktasına SSE passthrough yapar.

Claude Code CLI, Claude Desktop Third-Party Inference Gateway modu ve
Anthropic Messages API konuşan diğer yerel istemciler aynı uç noktayı
kullanabilir.

> **Önemli:** Bu proje yalnızca yerel/bireysel kullanım içindir. Anthropic
> tarafından resmi olarak desteklenmez, onlarla bağlantılı değildir ve Claude
> Code'un binary dosyası bu depoya dahil edilmemiştir. `ponte` sarmalayıcısı
> sisteminizdeki orijinal `claude` komutunu değiştirmeden `subprocess` ile
> başlatır. OpenAI, Anthropic ve DeepSeek hizmetlerine ilişkin kendi
> koşulları ve kullanım politikaları geçerlidir.

## Özellikler

- OpenAI OAuth 2.0 + PKCE, loopback callback (`127.0.0.1:<port>/callback`),
  dinamik istemci kaydı, kalıcı `urn:uuid:` host kimliği ve ID-token doğrulaması.
- Zorunlu `store: false` ve `stream: true` ile Responses API istekleri;
  stream olmayan Anthropic istekleri de sonuçta tek bir Messages yanıtına
  toplanır.
- Metin, resim, sistem/talimat, `tool_use`/`function_call` ve
  `tool_result`/`function_call_output` dönüşümü.
- OpenAI function tool'ları için **namespace** biçimi (varsayılan).
- `GET /v1/models`, `Authorization: Bearer` veya `x-api-key` kimlik doğrulaması.
- DeepSeek'te `deepseek-flash` ve `deepseek-v4-pro`; `claude-opus*` ailesi
  `deepseek-v4-pro` modeline, `claude-sonnet*` ve `claude-haiku*` aileleri
  `deepseek-flash` modeline eşlenir.
- Çalışırken TOML yapılandırmasını yeniden okuyan sağlayıcı/model yönlendirmesi.
- `ponte login openai`, `ponte serve`, `ponte update`, `ponte token` ve `ponte [--openai|--deepseek]
  [claude args...]` komutları; isteğe bağlı otomatik gateway başlatma.
- Warp Terminal'de ajan komut eşlemesiyle Claude Code sekme logosu.

## Doğrulama durumu

- Çevrimdışı test paketi bu depoda çalıştırılabilir: `pytest`.
- OpenAI, Claude Desktop ve DeepSeek uç nokta/alan bilgileri 2026-12-18'de
  resmi belgelerle karşılaştırıldı; ayrıntılar
  [`docs/official-references.md`](docs/official-references.md) içindedir.
- **Canlı OpenAI tool-format probe'u 2026-12-18'de `gpt-6.3-astra` ile
  çalıştırıldı.** Aynı `get_weather` aracı top-level ve namespace
  biçimlerinin ikisinde de HTTP 200, geçerli `function_call` ve
  `function_call_output` sonrasında tamamlanan final metni döndürdü. Ana
  çevirmen, resmi dokümanla uyumlu namespace biçimini varsayılan olarak
  kullanmaya devam ediyor. Sonuç tablosu ve ham kayıtlar
  [`docs/tool-format-verification.md`](docs/tool-format-verification.md) ile
  [`docs/probes/2026-12-18T150756Z/`](docs/probes/2026-12-18T150756Z/)
  altındadır.
- Varsayılan namespace hattı ayrıca gerçek OAuth hesabıyla
  `/v1/messages` üzerinden uçtan uca denendi. `tool_use` ile başlayan tur
  `tool_result` ile devam etti ve `end_turn` final metniyle tamamlandı.
  Ayrıntılar aynı doğrulama belgesindedir.
- **Claude Code CLI 2.1.332** ile `ponte --openai` üzerinden basit metin testi ve
  gerçek `Read` tool turu başarılı oldu. `tool_use` ve `tool_result` sonrasında
  final içerik döndü. Ayrıntılar
  [`docs/claude-code-verification.md`](docs/claude-code-verification.md) içindedir.

## Kurulum

Python 3.11+ gerekir. Claude Code CLI sisteminizde zaten kurulu olmalıdır;
Ponte onu paketlemez veya değiştirmez.

```bash
git clone https://github.com/selcukemreozer/ponte.git
cd ponte
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
ponte --help
```

`ponte` komutu `pyproject.toml` içindeki `[project.scripts]` girişiyle kurulur.

Komutu her terminalde, sanal ortam etkinleştirmeden kullanmak için kullanıcı
düzeyinde de kurabilirsiniz:

```bash
pipx install --editable .
# veya: uv tool install --editable .
ponte --version
```

Her iki yöntem de `ponte` komutunu `~/.local/bin` altına bağlar; bu dizin
`PATH` içinde olmalıdır.

`ponte: command not found` alırsanız yeni bir terminal açın veya mevcut zsh
oturumunda `rehash` çalıştırın. Hâlâ bulunamıyorsa `~/.local/bin` dizinini
`PATH`'e ekleyin.

İlk çalıştırmada kullanıcıya özel yapılandırma
`~/.ponte/config.toml` konumunda oluşturulur. Örnek için
[`config.example.toml`](config.example.toml) dosyasına bakın. Yapılandırma
arama sırası: `PONTE_CONFIG`, çalışma dizinindeki `config.toml`, sonra
`~/.ponte/config.toml`. `PONTE_HOME` tüm yerel dosyaların kökünü
değiştirebilir. `config.toml`, token'lar ve probe çıktıları `.gitignore`
tarafından korunur; repoda sabit API anahtarı, token veya OAuth `client_id`
yoktur.

## Güncelleme

Editable kurulumu upstream'iyle karşılaştırıp güncellemek için:

```bash
ponte update
```

Komut yalnızca git klonundan yapılan editable kurulumlarda çalışır.
`git fetch` sonrasında yerel dal uzak dalın gerisindeyse `git merge --ff-only`
ile ilerletilir. Yerel dal uzaktan ileriyse ya da iki dal ayrışmışsa hiçbir
değişiklik zorla ezilmez; ayrışmış geçmişte komut hata verir. Çalışma
ağacındaki değişiklikler birleştirmeyi engelliyorsa güncelleme yine uygulanmaz.
`pyproject.toml` değiştiyse bağımlılıkları yenilemek için kurulum komutunu
yeniden çalıştırın. Güncellemeden sonra çalışan gateway'i yeniden başlatmak
için `ponte stop` ardından `ponte serve` (veya yeni bir `ponte` oturumu)
kullanın.

## Hızlı başlangıç

### DeepSeek

```bash
export DEEPSEEK_API_KEY="<deepseek-api-key>"
ponte --deepseek
```

API anahtarı yalnızca ortamda kalmak zorunda değildir; gitignore'lu yerel
`config.toml` içinde de tutulabilir:

```toml
[providers.deepseek]
api_key = "<yalnızca-yerel-anahtar>"
```

`DEEPSEEK_BASE_URL` ortam değişkeni veya `providers.deepseek.base_url` ile uç
nokta değiştirilebilir. Varsayılan değer
`https://api.deepseek.com/anthropic` ve istek yolu
`/anthropic/v1/messages` şeklindedir. DeepSeek API'sinin desteklemediği
`redacted_thinking`, `search_result`, MCP tool blokları gibi içerikler için
açık bir 400 hatası döndürülür. 2026-12-18 tarihli güncel DeepSeek belgesi
user mesajlarındaki `document` bloklarının `text`/`file` kaynaklarıyla
desteklendiğini söylediği için bu bloklar silinmez.

### OpenAI: Sign in with ChatGPT

```bash
ponte login openai
```

Komut sistem tarayıcısını açar, PKCE ile yetkilendirme yapar ve yerel
callback'i dinler. İlk girişte `client_id=dynamic_agent_client`,
`agent_name_hint=Ponte` ve kalıcı `ext_agent_host_id` kullanılır; callback'in
döndürdüğü `oaiapp_...` istemci kimliği saklanır. İstenen kapsamlar
`openid profile email offline_access resource.invoke
chatgpt.tokens.use.direct`, kaynak `https://api.openai.com/v1` değeridir.
Tarayıcıda ChatGPT plan kullanımı izni istenir.

Token'lar `~/.ponte/credentials.json` (0600), host kimliği
`~/.ponte/host-id.json` ve istemci kaydı
`~/.ponte/openai-registration.json` dosyalarında tutulur. Erişim token'ı
süresi dolmadan yenilenir; yeni refresh token rotasyonlu olarak atomik
kaydedilir ve eşzamanlı yenilemeler kilitlenir. Token'lar kaynak dosyalara
yazılmaz.

OAuth uç noktaları `config.toml` içinde yapılandırılabilir. Varsayılanlar
2026-12-18'de `https://auth.openai.com/.well-known/openid-configuration`
belgesiyle doğrulandı:

| Amaç | Varsayılan |
|------|------------|
| Authorize | `https://auth.openai.com/api/accounts/authorize` |
| Token | `https://auth.openai.com/api/accounts/oauth/token` |
| Revocation | `https://auth.openai.com/api/accounts/oauth/revoke` |
| JWKS | `https://auth.openai.com/.well-known/jwks.json` |

`ponte login openai` bu değerleri canlı OIDC belgesiyle karşılaştırır. Gateway
açılışı da varsayılan olarak doğrulama yapar; sonuç `GET /healthz` içindeki
`oauth_endpoints` alanından görülebilir. Doğrulama ağ hatası nedeniyle
çalışamazsa gateway'i yalnızca bu yüzden durdurmaz; eşleşmeyen uç noktalar
uyarı günlüğüne yazılır. Güncel değerleri denetlemek için
`docs/official-references.md` ve OpenAI OIDC belgesine bakın.

### Claude Code CLI

> **Önemli:** `claude` komutunu doğrudan çalıştırmak, bu terminalde aşağıdaki
> ortam değişkenleri export edilmiş değilse Ponte'yi devreye sokmaz; Claude
> Code kayıtlı eski claude.ai hesabıyla açılmaya devam eder. Ponte üzerinden
> çalıştırmak için `ponte --openai` / `ponte --deepseek` kullanın ya da aşağıdaki
> değişkenleri aynı terminalde export edin. Kayıtlı claude.ai hesabı arayüzde
> görünse bile `ponte` alt sürecinde `ANTHROPIC_AUTH_TOKEN` önceliklidir; hangi
> modelin kullanıldığını `--output-format json` çıktısındaki `modelUsage`
> alanından doğrulayabilirsiniz.

Doğrudan ortam değişkenleriyle:

```bash
ponte serve  # ayrı bir terminalde; token dosyasını oluşturur
ponte token  # yerel gateway token'ını yazdırır

export ANTHROPIC_BASE_URL="http://127.0.0.1:<port>"
export ANTHROPIC_AUTH_TOKEN="<yerel-gateway-token>"
export CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1
claude
```

Port varsayılan olarak `8787`'dir; `<port>` yerine yapılandırdığınız portu
koyun. `ponte token` çıktısı bir sırdır, paylaşılmamalıdır.

Veya sarmalayıcı ile:

```bash
ponte --openai                    # OpenAI OAuth oturumu
ponte --deepseek                  # DeepSeek API anahtarı
ponte --openai --model opus       # kalan argümanlar claude'a aynen gider
ponte                             # config.toml içindeki default_provider
```

`ponte` gateway ayakta değilse arka planda `python -m ponte serve` başlatır,
`/healthz` ve `/v1/auth-check` ile hazır olduğunu doğrular. Başlatma sorunu
olursa `~/.ponte/logs/gateway.log` dosyasının son satırlarını gösterir.
Gateway'i elle başlatmak için `ponte serve` kullanılabilir.

`ponte serve` çalıştırırken `address already in use` görürseniz gateway zaten
arka planda çalışıyordur; ikinci sunucuya gerek yoktur. Mevcut gateway'i
kapatmak için `ponte stop`, ardından ön planda yeniden başlatmak için
`ponte serve` kullanın. Claude Code oturumlarını kapatmak arka plandaki
gateway'i kendiliğinden durdurmaz.

Sarmalayıcı yalnızca alt sürecin ortam kopyasına şunları ekler:

- `ANTHROPIC_BASE_URL=http://127.0.0.1:<port>`;
- `ANTHROPIC_AUTH_TOKEN=<yerel-gateway-token>`;
- `CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY=1`;
- seçilen sağlayıcıya yönlendirilen `ANTHROPIC_MODEL`,
  `ANTHROPIC_DEFAULT_SONNET_MODEL`, `ANTHROPIC_DEFAULT_OPUS_MODEL`,
  `ANTHROPIC_DEFAULT_HAIKU_MODEL`, `ANTHROPIC_DEFAULT_FABLE_MODEL` ve eski
  sürümler için `ANTHROPIC_SMALL_FAST_MODEL`. Fable girişi de seçilen
  sağlayıcının Opus alias'ına bağlanır; böylece menüdeki built-in Fable
  seçimi varsayılan sağlayıcıya kaymaz.

Bu nedenle farklı terminallerde `ponte --openai` ve `ponte --deepseek` oturumları
birbirinin ortamını değiştirmez. Her çocuk süreç kendi sağlayıcısına yönlendirilen
model kimliğini taşır: varsayılan sağlayıcı için öneksiz `claude-...`, diğer
sağlayıcı için `openai/...` veya `deepseek/...` öneki. Varsa `ANTHROPIC_API_KEY`,
`CLAUDE_CODE_OAUTH_TOKEN` ve doğrudan bulut sağlayıcı anahtarları yalnızca
çocuk ortamından çıkarılır. Orijinal
`claude` binary'si bulunur ve `subprocess` ile değiştirilmeden çalıştırılır;
çıkış kodu sarmalayıcı tarafından aynen döndürülür.

### Warp Terminal sekme logosu

Warp, CLI ajanlarının sekme simgesini çalıştırılan komutun ilk kelimesine göre
gösterir. `ponte` Warp'ın yerleşik ajan listesinde olmadığı için varsayılan
olarak terminal simgesi görünür. Warp şu anda komut başına özel SVG simge
yüklemeye izin vermiyor ([warpdotdev/warp#13519](https://github.com/warpdotdev/warp/issues/13519));
bunun yerine `ponte` komutunu Warp'ın Claude Code ajanıyla eşleyin. Ponte
zaten orijinal Claude Code CLI'sini sardığı için sekmede Claude Code logosu
ve ajan araç çubuğu görünür.

Warp ayarlarındaki **Settings > Agents > Third party CLI agents > Commands that
enable the toolbar** bölümüne `^ponte(\s|$)` desenini ekleyip **Claude Code**
seçin; veya `~/.warp/settings.toml` dosyasına şu satırları ekleyip Warp'ı
yeniden başlatın:

```toml
[agents.third_party]
cli_agent_toolbar_enabled_commands = { "^ponte(\\s|$)" = "Claude" }
```

Ponte sekme başlığına dokunmaz; başlığı Claude Code'a ve sizin verdiğiniz
oturum adına bırakır.

## Claude Desktop: Third-Party Inference (Gateway)

Önce gateway'i başlatın (`ponte serve` veya bir `ponte` oturumu) ve yerel gateway
token'ını `ponte token` ile öğrenin.

1. Claude Desktop'ta **Help > Troubleshooting > Enable Developer Mode** seçin
   ve uygulamayı yeniden başlatın.
2. **Developer > Configure Third-Party Inference...** ekranını açın.
3. **Inference provider** olarak **Gateway** seçin.
4. **Base URL** alanına `http://127.0.0.1:<port>` girin. **Sonuna `/v1`
   eklemeyin**; uygulama `/v1/messages` yolunu kendisi ekler.
5. **Credential kind** için **Static API key** seçin. **Gateway auth scheme**
   için `Bearer` (varsayılan) veya `x-api-key` seçin. **Gateway API key**
   alanına yerel gateway token'ını girin.
6. **Apply Changes** / **Save & Restart** ile değişiklikleri uygulayın; ardından
   Claude Desktop'ı tamamen kapatıp yeniden açın. Desktop bu yapılandırmayı
   yalnızca açılışta okur.

Bu ayar Claude Desktop'ta yalnızca Code sekmesini değil, **Chat ve Cowork
dahil tüm masaüstü oturumlarını** gateway üzerinden geçirir.

Desktop, loopback dışındaki adreslerde düz HTTP kabul etmez; HTTPS zorunludur.
Ponte yalnızca `127.0.0.1`/loopback üzerinde düz HTTP sunar ve uzak dağıtım
için tasarlanmamıştır. Loopback dışı erişim gerekiyorsa HTTPS sonlandırması
yapan ayrı bir ters vekil gerekir; bu destek bu projenin kapsamında değildir.

### Model keşfi ve Test connection

Claude Code ve Claude Desktop model listesinin ilk sırasını test bağlantısı
ve/veya model seçici için kullanabilir. `GET /v1/models` yanıtının başına
varsayılan sağlayıcının Claude tarafından tanınabilen **tam** gateway kimliği
konur. Varsayılan sağlayıcı için aile alias'ları öneksizdir:

- Varsayılan `deepseek` için ilk kayıt `claude-sonnet-5-5` olur ve
  `deepseek-flash` modeline eşlenir.
- Varsayılan `openai` için ilk kayıt yine `claude-sonnet-5-5` olur ve
  OpenAI model eşlemesindeki `claude-sonnet*` hedefine gider.
- Varsayılan olmayan sağlayıcının Claude alias'ları `openai/claude-opus-5-5`
  veya `deepseek/claude-sonnet-5-5` gibi önekli kalır. Ham provider modelleri
  (`openai/gpt-6.3-astra`, `deepseek/deepseek-flash`) da API yanıtında bulunur.

Claude Code, keşif listesinde yalnızca `claude` veya `anthropic` içeren
kimlikleri gösterir. Claude Desktop ise bundan daha katıdır: kimliğinde başka
bir sağlayıcının adı (`openai`, `deepseek`, `gpt`) geçen modelleri de eler.
Bu yüzden varsayılan sağlayıcının native modelleri, sağlayıcı adı içermeyen
öneksiz `claude-gateway-...` keşif alias'larıyla sunulur:

- Varsayılan `openai` için `claude-gateway-6.3-astra` modeli `gpt-6.3-astra`
  modeline, `claude-gateway-6.2-sol` ise `gpt-6.2-sol` modeline gider.
  Model seçicide `OpenAI · GPT-6.3-Astra` gibi görünürler.
- Varsayılan `deepseek` için `claude-gateway-flash` modeli `deepseek-flash`
  modeline, `claude-gateway-v4-pro` ise `deepseek-v4-pro` modeline gider.
- Varsayılan olmayan sağlayıcıda aynı keşif alias'ları
  `openai/claude-gateway-6.3-astra` veya `deepseek/claude-gateway-flash`
  biçiminde önekli listelenir.

Native `openai/gpt-6.3-astra` veya `deepseek/deepseek-flash` kimliği API
yanıtından silinmez; doğrudan `--model` ile kullanılabilir. Bunlar Claude
Desktop'un otomatik keşif süzgecine takıldığı için Desktop seçicide görünmez.

Claude uyumlu yönlendirme kimlikleri bu istemci süzgeçlerini aşmak için
gereklidir. Liste boşsa veya istemci `/v1/models` çağırmazsa
öneksiz Claude aile adları `model_map` üzerinden varsayılan sağlayıcının
modeline düşer; `default_provider` ve eşlemeler `config.toml` içinde tanımlıdır.
İlk modelin çalışması için seçili sağlayıcının kimlik bilgisinin yapılandırılmış
olması gerekir; örneğin DeepSeek için `DEEPSEEK_API_KEY`, OpenAI için
`ponte login openai`.

Model keşfi Claude Code ve Claude Desktop açılışında yapılır; yeni listeyi
görmek için Claude Code oturumunu veya Desktop uygulamasını kapatıp yeniden
açın. OpenAI hesap kataloğu gateway tarafında
5 dakikaya kadar önbelleklenir; yeni bir model ilk anda görünmezse bu süreyi
bekleyin veya gateway'i yeniden başlatın.

`Test connection` sırasında gelebilecek kısa, araçsız `POST /v1/messages`
istekleri (stream açık veya kapalı) 200 OK ve geçerli bir Messages API JSON/SSE
yanıtı döndürür. İstenen modelin uç noktası `/v1/messages`; Base URL'e `/v1`
yazılmaz.

## Yapılandırma ve yönlendirme

`default_provider` tek satırda `"openai"` veya `"deepseek"` olarak
değiştirilebilir. Gateway yapılandırma dosyasının mtime/boyutunu her istekte
kontrol eder; değişikliği yeniden başlatmadan sonraki isteğe uygular. Model
eşlemeleri sağlayıcı tablosunda glob desenleridir:

```toml
default_provider = "deepseek"
gateway_host = "127.0.0.1"
gateway_port = 8787

[providers.deepseek.model_map]
"claude-opus*" = "deepseek-v4-pro"
"claude-sonnet*" = "deepseek-flash"
"claude-haiku*" = "deepseek-flash"
```

İstekteki `model` alanı:

- `deepseek/...` önekli istekler doğrudan DeepSeek adaptörüne gider.
- `openai/...` önekli istekler doğrudan OpenAI Responses adaptörüne gider.
- Önek yoksa `default_provider` kullanılır (veya `DEFAULT_PROVIDER` ortam
  değişkeni).

Önek çıkarıldıktan sonra sağlayıcının `model_map` tablosu uygulanır. Üst
düzey `model_map` tablosu da desteklenir (sağlayıcıya özel tablo varsa o
önceliklidir). Örnek dosyadaki `openai` eşlemeleri ve `claude_model_aliases`
birlikte kullanılır. OpenAI model kimlikleri hesabın canlı
`GET /v1/models` yanıtından alınmaya çalışılır; alınamazsa yapılandırılan
yedek katalog kullanılır. Claude keşif uyumluluğu isteğe bağlı olarak
`claude_model_aliases` ile değiştirilebilir; bu listedeki adların `claude`
veya `anthropic` içermesi gerekir.

`tool_format` (varsayılan `"namespace"`) ve `tool_namespace` (varsayılan
`"ponte"`) `[providers.openai]` altında ayarlanır. Resmi ChatGPT-plan
önizlemesi function tool'ların namespace veya `additional_tools` içinde
verilmesini söyler. Canlı probe'da `"top-level"` biçimi de kabul edildi;
ancak resmi belgeyle uyumlu ve canlı olarak gateway hattından doğrulanmış
varsayılan namespace olarak kaldı. Ayrıntılar için
`docs/tool-format-verification.md` ve `scripts/probe_tool_format.py`.

## API yüzeyi

| Uç nokta | Amaç |
|----------|------|
| `POST /v1/messages` | Anthropic Messages; `stream: true` ile SSE, değilse JSON |
| `GET /v1/models` | Varsayılan sağlayıcı için öneksiz Claude keşif kimlikleri; diğerleri önekli |
| `GET /v1/auth-check` | `ponte` sarmalayıcısının hızlı token doğrulaması |
| `GET /healthz` | Kimlik gerektirmeyen sağlık ve OAuth doğrulama durumu |
| `GET`/`HEAD /api/hello` | Claude Code isteğe bağlı bağlantı ısıtma probe'u |

`/v1/messages`, `/v1/models` ve `/v1/auth-check` için yerel token hem
`Authorization: Bearer <token>` hem de `x-api-key: <token>` başlığından kabul
edilir. İki başlıktan biri geçerliyse istek yetkilendirilir. Gelen
`anthropic-version` ve `anthropic-beta` başlıkları bu sürümde doğrulanmaz ve
upstream'e taşınmaz; bilinmeyen beta değerleri 400 hatasına neden olmaz. Bu
güvenli yok sayma, beta başlığına bağlı Anthropic'e özgü özelliklerin
upstream'de etkinleşmeyeceği anlamına gelir.

OpenAI giden isteği her zaman `store: false`, `stream: true` ve `input`
dizisi taşır. Anthropic isteğindeki `temperature`, `top_p`, `top_k`,
`max_tokens`, `stop_sequences`, `metadata`, `thinking` gibi bu rotada
desteklenmeyen alanlar istekten çıkarılır ve OpenAI'ye gönderilmez. Çevirmen
yalnızca desteklenen alanları üretir. Hata yanıtları Anthropic
`{"type":"error","error":{"type":...,"message":...}}` zarfına çevrilir.

DeepSeek yolunda istek gövdesi Anthropic Messages olarak olduğu gibi kalır;
yalnızca model adı çözümlenir, giden istekte `model` ve `stream` güncellenir.
SSE baytları istemciye değiştirilmeden aktarılır. DeepSeek'in desteklemediği
içerik blokları ağ isteğinden önce net bir 400 hatasıyla reddedilir.

## Güvenlik ve gizlilik

- Token dosyaları atomik olarak yazılır, dizin `0700`, dosyalar `0600`
  izinleriyle korunur (POSIX). Bu dosyaları veya `ponte token` çıktısını
  paylaşmayın, repoya eklemeyin.
- OAuth authorization URL'lerindeki `id_token_hint` terminale yazdırılmaz.
  Hiçbir token isteğe, URL'ye veya kaynağa gömülmez.
- Gateway yalnızca loopback adresinde çalışır. Loopback dışı host ile düz HTTP
  başlatma reddedilir; Claude Desktop zaten loopback dışında HTTPS ister.
- DeepSeek anahtarı `DEEPSEEK_API_KEY` ortamından veya gitignore'lu yerel
  `config.toml` içinden okunur.
- Token rotasyonu eşzamanlı isteklerde `filelock` ile sıraya sokulur; eski
  refresh token iki süreç tarafından yarış halinde kullanılmaz. Yenileme
  başarısız olursa hata koduna göre kullanılamayan token'lar temizlenir ve
  yeniden `ponte login openai` istenir.
- ChatGPT OAuth ve Responses çağrıları yalnızca OpenAI'nin resmi uç noktalarına
  gider; ChatGPT web arka uçları kullanılmaz. Bu proje OpenAI veya Anthropic
  tarafından desteklenmez veya onlarla bağlantılı değildir.

## Test ve doğrulama

```bash
source .venv/bin/activate
pytest
python scripts/probe_tool_format.py --dry-run
```

Test paketi; OAuth/PKCE akışı, token rotasyonu ve hata temizliği, çeviri ve
SSE durum makinesi, OpenAI/DeepSeek sağlayıcıları, yönlendirme, Desktop
başlık esnekliği, model keşfi sırası, `ponte` sarmalayıcısının gerçek bir gateway
başlatması ve alt-süreç ortam izolasyonunu kapsar. Bir gerçek ağ çağrısı veya
gerçek OAuth hesabı gerektiren canlı tool-format probe'u opt-in'dir; bu repodaki
2026-12-18 koşusunun kanıtları `docs/probes/2026-12-18T150756Z/` altındadır.

Probe sonrası yorumlama için `docs/tool-format-verification.md`, resmi kaynak
bağlantıları ve 2026-12-18 tarihli değerler için
`docs/official-references.md` dosyasına bakın.

## Bilinen sınırlamalar

- OAuth giriş akışı kullanıcı etkileşimi gerektirir; canlı probe için geçerli
  bir OpenAI OAuth oturumu gerekir.
- Yerleşik TLS yoktur; yalnızca loopback düz HTTP desteklenir.
- Barındırılan çok kullanıcılı kullanım, hesap seçici ve merkezi yönetim yoktur.
- Yalnızca istemci tarafından tanımlanan function tool'ları OpenAI'ye çevrilir;
  yerleşik web search/code interpreter gibi sunucu tarafı Anthropic tool'ları
  için açık hata döner.
- Anthropic'e özgü beta başlıkları upstream'e aktarılmadığı için bunlara bağlı
  deneysel istemci özellikleri kullanılamaz.
- DeepSeek yolunda belirtilen desteklenmeyen içerik blokları temizlenmek
  yerine 400 ile reddedilir. Güncel DeepSeek belgesinin desteklediği
  `document` blokları (user mesajı, `text`/`file` kaynağı) geçirilir.
- OpenAI model eşlemeleri hesabın canlı model kataloğuna göre değişebilir;
  yedek katalogdaki sabit örnek model hesabınızda bulunmayabilir.

## Resmi kaynaklar

- [Sign in with ChatGPT: OpenAI Developers](https://developers.openai.com/siwc/token-sharing-open-source/)
- [Sign in with ChatGPT: Registration and sign-in](https://developers.openai.com/siwc/token-sharing-open-source/sign-in)
- [Sign in with ChatGPT: Accounts and sessions](https://developers.openai.com/siwc/token-sharing-open-source/profiles-and-sessions)
- [Sign in with ChatGPT: Preview limitations](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
- [OpenAI Responses: Function calling](https://developers.openai.com/api/docs/guides/function-calling)
- [Claude Code: LLM gateway protocol](https://code.claude.com/docs/en/llm-gateway-protocol)
- [Claude Desktop: Deploy on 3P with an LLM gateway](https://claude.com/docs/third-party/claude-desktop/gateway)
- [DeepSeek: Using the Anthropic API](https://api-docs.deepseek.com/guides/anthropic_api/)

## Lisans

[MIT](LICENSE)
