# Ponte

## What This Is

Ponte, yerel ve tek kullanıcılı bir AI gateway'idir. Anthropic Messages API
isteklerini OpenAI Responses API'ye çevirerek "Sign in with ChatGPT" OAuth
erişimini kullanır; ayrıca DeepSeek'in Anthropic uyumlu uç noktasına doğrudan
geçiş yapabilir. Claude Code CLI ve Claude Desktop Third-Party Inference
Gateway istemcileri aynı yerel uç noktayı kullanabilir.

## Core Value

Claude istemcilerine, yerel makineden çıkmayan ve kullanıcının seçtiği
sağlayıcıya giden güvenilir bir Anthropic Messages uyumluluk katmanı sunmak.

## Requirements

### Validated

- ✓ Yerel token dosyalarını koruyan, yeniden başlatmalarda aynı kalan OAuth
  host kimliği ve PKCE tabanlı OpenAI OAuth akışı — Phase 1.
- ✓ OpenAI Responses API için güvenli, akışlı ve çift yönlü Anthropic
  Messages protokol çevirisi — Phase 3, canlı gateway smoke dahil.
- ✓ Namespace/top-level function tool biçimlerinin resmi doküman ve canlı
  probe ile doğrulanması — Phase 2; 2026-12-18 canlı probe, iki biçim de başarılı.
- ✓ OpenAI OAuth ve DeepSeek sağlayıcıları arasında önek ve yapılandırma
  tabanlı yönlendirme — Phase 4.
- ✓ Claude Desktop 3P Gateway uyumluluğu ve `ponte` sarmalayıcı CLI'si — Phase 5.
- ✓ Kapsamlı çevrimdışı testler, README ve güncel resmi kaynak referansları — Phase 5.

### Active

(None — v1 yerel doğrulama tamamlandı)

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

- Proje deposu: `~/Documents/GitHub/ponte` (GitHub klasörü, uzak deposuz).
- Başlangıç tarihi: 2026-12-18.
- Python 3.11+ hedefi; geliştirme ortamındaki Python 3.14.
- GSD v2.78.1 kullanılır; yol haritası beş dikey dilime ayrılmıştır.
- 2026-12-18 canlı probe'u (`gpt-6.3-astra`): resmi SIWC belgesi function
  tool'ları namespace/additional_tools altında listelerken API aynı aracı
  doğrudan top-level `type: "function"` biçiminde de kabul etti. İki biçim de
  HTTP 200, geçerli `function_call` ve `function_call_output` sonrasında final
  metni döndürdü. Ana çevirmen varsayılan olarak namespace'te kaldı; ham
  kanıtlar `docs/probes/2026-12-18T150756Z/` altındadır.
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
| Paket adı `ponte`, komut `ponte` | Depo adı Ponte; kısa komut günlük kullanımı kolaylaştırır | ✓ Good |
| OpenAI function tool varsayılanı namespace | Resmi SIWC önizleme notu namespace/additional_tools der; canlı probe top-level'ın da çalıştığını gösterdi | ✓ Good — varsayılan namespace, canlı doğrulandı |
| Claude uyumlu, sağlayıcı önekli keşif kimlikleri | Claude Code/Desktop model filtresi `claude`/`anthropic` arar | ✓ Good |
| DeepSeek'de yerel Anthropic uç noktası passthrough | Çift çeviri yapmadan araç ve düşünme bloklarını korur | ✓ Good |
| Uzak sunucu/TLS kapsam dışı | Yerel tek kullanıcılı güvenlik sınırını korur | ✓ Good |

---
*Last updated: 2026-12-18 after the live OAuth function-tool probe and gateway smoke test*
