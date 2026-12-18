# AllCode

## What This Is

AllCode, yerel ve tek kullanıcılı bir AI gateway'idir. Anthropic Messages API
isteklerini OpenAI Responses API'ye çevirerek "Sign in with ChatGPT" OAuth
erişimini kullanır; ayrıca DeepSeek'in Anthropic uyumlu uç noktasına doğrudan
geçiş yapabilir. Claude Code CLI ve Claude Desktop Third-Party Inference
Gateway istemcileri aynı yerel uç noktayı kullanabilir.

## Core Value

Claude istemcilerine, yerel makineden çıkmayan ve kullanıcının seçtiği
sağlayıcıya giden güvenilir bir Anthropic Messages uyumluluk katmanı sunmak.

## Requirements

### Validated

(None yet — ship to validate)

### Active

- [ ] Yerel token dosyalarını koruyan, yeniden başlatmalarda aynı kalan OAuth
  host kimliği ve PKCE tabanlı OpenAI OAuth akışı.
- [ ] OpenAI Responses API için güvenli, akışlı ve çift yönlü Anthropic
  Messages protokol çevirisi.
- [ ] Namespace/top-level function tool biçimlerinin resmi doküman ve canlı
  probe ile doğrulanması; çalışan biçimin çevirmene sabitlenmesi.
- [ ] OpenAI OAuth ve DeepSeek sağlayıcıları arasında önek ve yapılandırma
  tabanlı yönlendirme.
- [ ] Claude Desktop 3P Gateway uyumluluğu ve `gw` sarmalayıcı CLI'si.
- [ ] Kapsamlı çevrimdışı testler, README ve güncel resmi kaynak referansları.

### Out of Scope

- Barındırılan çok kullanıcılı servis veya uzaktan yönetim — proje yalnızca
  loopback üzerinde, tek kullanıcı için tasarlanır.
- Claude Code binary'sini yeniden dağıtmak veya değiştirmek — sarmalayıcı
  yalnızca sistemdeki orijinal çalıştırılabilir dosyayı başlatır.
- OpenAI hesap/abonelik paylaşımı veya ChatGPT web arka uçlarının kullanımı —
  yalnızca resmi Sign in with ChatGPT ve Responses API akışı kullanılır.
- Yerleşik TLS sonlandırma — loopback dışı bir adres kullanılacaksa HTTPS
  sonlandırması ayrı bir ters vekilde yapılmalı ve README'de belirtilmelidir.

## Context

- Proje deposu: `~/Documents/GitHub/AllCode` (GitHub klasörü, uzak deposuz).
- Başlangıç tarihi: 2026-12-18.
- Python 3.11+ hedefi; geliştirme ortamındaki Python 3.14.
- GSD v2.78.1 kullanılır; yol haritası beş dikey dilime ayrılmıştır.
- Resmi OpenAI SIWC belgeleri function tool'ların namespace içinde
  gruplanmasını veya `additional_tools` ile verilmesini söyler; açık top-level
  `type: "function"` biçiminin bu plan kapsamındaki doğrudan rota tarafından
  reddedilebileceği varsayılır ve canlı probe ile doğrulanmalıdır.
- Claude Desktop'un otomatik model keşfi yalnızca kimliği `claude` veya
  `anthropic` içeren modelleri gösterir. Bu nedenle gateway, sağlayıcı önekli
  Claude uyumlu yönlendirme kimlikleri sunacak; sağlayıcıların yerel model
  kimlikleri de listede korunacaktır.

## Constraints

- **Gizlilik**: Token'lar yalnızca kullanıcı dizinindeki izinleri kısıtlanmış
  yerel dosyalarda tutulur; kaynak ağaçta sabit OAuth `client_id` veya API
  anahtarı bulunmaz.
- **Uyumluluk**: Gelen API Anthropic Messages olmalı; OpenAI tarafında her
  istekte `store: false` ve `stream: true` zorunludur.
- **Güvenilirlik**: Dönen SSE dizisi `message_start` ile başlar,
  `message_stop` ile biter; yarım kalan akış başarı sayılmaz.
- **Bağımlılıklar**: Python 3.11+, FastAPI, Uvicorn, httpx, pytest ve
  ID-token doğrulaması için PyJWT/cryptography.
- **Kapsam disiplini**: Canlı OAuth probe'u kullanıcı hesabı gerektirir; probe
  çalıştırılmadan sonucu doğrulanmış sayma.

## Key Decisions

| Decision | Rationale | Outcome |
|----------|-----------|---------|
| Paket adı `allcode`, komut `gw` | Depo adı AllCode; kısa komut günlük kullanımı kolaylaştırır | ✓ Good |
| OpenAI function tool varsayılanı namespace | Resmi SIWC önizleme notu function tool'ların namespace içinde verilmesini söyler | — Pending (canlı probe) |
| Claude uyumlu, sağlayıcı önekli keşif kimlikleri | Claude Code/Desktop model filtresi `claude`/`anthropic` arar | ✓ Good |
| DeepSeek'de yerel Anthropic uç noktası passthrough | Çift çeviri yapmadan araç ve düşünme bloklarını korur | ✓ Good |
| Uzak sunucu/TLS kapsam dışı | Yerel tek kullanıcılı güvenlik sınırını korur | ✓ Good |

---
*Last updated: 2026-12-18 after implementation and offline verification*
