# Roadmap: Ponte

## Overview

Ponte, önce güvenli OAuth ve yapılandırma temelini, ardından tool biçimi
kanıtını ve OpenAI protokol çevirisini kurar. Sağlayıcı adaptörleri ve
yönlendirme üstüne eklenir; son dilim Claude Desktop uyumluluğu, `ponte`
sarmalayıcısı, dokümantasyon ve uçtan uca doğrulamayı tamamlar.

## Phases

- [x] **Phase 1: Foundation and OAuth** - Paket, yapılandırma, güvenli depolama,
  host kimliği ve yenileme rotasyonlu OAuth akışı.
- [x] **Phase 2: Tool-format contract** - Top-level ve namespace probe'u;
  çalışan biçimin kanıtı ve tool akışı sözleşme testleri.
- [x] **Phase 3: OpenAI translation** - İki yönlü istek/yanıt/SSE çevirisi ve
  Messages HTTP yüzeyi.
- [x] **Phase 4: Provider routing** - DeepSeek passthrough, ortak adaptör
  arayüzü, dinamik yapılandırma ve model keşfi.
- [x] **Phase 5: Desktop, CLI and docs** - Desktop uyumluluğu, `ponte` sarmalayıcı,
  README, güvenlik ve son doğrulama.

## Phase Details

### Phase 1: Foundation and OAuth
**Goal**: Kullanılabilir bir Python paketi ve güvenli OpenAI oturum yaşam
döngüsü sağla.
**Depends on**: Nothing
**Requirements**: FOUND-01..03, OAUTH-01..08
**Success Criteria**:
  1. Kurulum ve `ponte --help` çalışır; token içermeyen örnek yapılandırma vardır.
  2. OAuth callback/PKCE akışı sahte token uç noktasıyla test edilir.
  3. Refresh rotasyonu iki eşzamanlı yenilemede eski token'ı kaybetmez.
**Plans**: 1 plan

Plans:
- [x] 01-01: Foundation and OAuth implementation

### Phase 2: Tool-format contract
**Goal**: Hangi function tool biçiminin ChatGPT plan kullanımıyla çalıştığını
ölçülebilir biçimde belirle ve çevirmen testini sabitle.
**Depends on**: Phase 1
**Requirements**: TOOL-01..04
**Success Criteria**:
  1. Probe iki biçimi ayrı isteyip SSE olaylarını dosyaya kaydeder.
  2. Başarılı function_call ve function_call_output zinciri raporlanır.
  3. Çevrimdışı testler namespace mapping ve iki adımlı tool akışını doğrular.
**Plans**: 1 plan

Plans:
- [x] 02-01: Tool probe and contract tests

### Phase 3: OpenAI translation
**Goal**: Anthropic Messages istemcisine OpenAI Responses arkasında akışlı ve
araç kullanabilen tam çeviri sun.
**Depends on**: Phase 2
**Requirements**: TRANS-01..07
**Success Criteria**:
  1. İstenen her dış istek `store: false`, `stream: true` içerir.
  2. Metin ve tool çağrıları geçerli Anthropic SSE'si olarak akar.
  3. Non-stream istek, tool_result geri dönüşü ve hatalar test edilir.
**Plans**: 1 plan

Plans:
- [x] 03-01: Translation layer and Messages endpoint

### Phase 4: Provider routing
**Goal**: OpenAI OAuth ve DeepSeek arasında çakışmasız, yapılandırılabilir
sağlayıcı geçişi sun.
**Depends on**: Phase 3
**Requirements**: ROUTE-01..06
**Success Criteria**:
  1. Önekli ve öneksiz model istekleri doğru adaptöre gider.
  2. DeepSeek SSE yanıtı değiştirilmeden akar; hatalar bozulmaz.
  3. `/v1/models` ilk girdisi keşfedilebilir çalışan bir tam kimliktir.
**Plans**: 1 plan

Plans:
- [x] 04-01: Provider adapters, router and model catalog

### Phase 5: Desktop, CLI and docs
**Goal**: Projeyi Claude Code ve Claude Desktop'ta doğrudan kullanılabilir hale
getir, kullanım ve güvenlik sınırlarını belgele.
**Depends on**: Phase 4
**Requirements**: DESK-01..04, CLI-01..04, DOC-01..02
**Success Criteria**:
  1. Bearer ve x-api-key ile Test connection tarzı istek 200 döner.
  2. `ponte` gateway'i gerektiğinde başlatır ve yalnızca alt sürece ortam verir.
  3. README kurulum, Desktop adımları, uyarılar ve kaynak doğrulamasını içerir.
**Plans**: 1 plan

Plans:
- [x] 05-01: Desktop compatibility, CLI, README and verification

## Progress

| Phase | Plans Complete | Status | Completed |
|-------|----------------|--------|-----------|
| 1. Foundation and OAuth | 1/1 | Complete | 2026-12-18 |
| 2. Tool-format contract | 1/1 | Complete — top-level ve namespace canlı probe'u başarılı | 2026-12-18 |
| 3. OpenAI translation | 1/1 | Complete | 2026-12-18 |
| 4. Provider routing | 1/1 | Complete | 2026-12-18 |
| 5. Desktop, CLI and docs | 1/1 | Complete | 2026-12-18 |
