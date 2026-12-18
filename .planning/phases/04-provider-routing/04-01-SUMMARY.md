# Phase 4 Summary: Provider routing

**Completed:** 2026-12-18
**Plan:** 04-01

## Delivered

- `providers/base.py`, `providers/openai_oauth.py` ve
  `providers/deepseek.py` ortak adaptör arayüzü.
- `openai/` ve `deepseek/` önek yönlendirmesi; öneksiz modelde
  `default_provider`/`DEFAULT_PROVIDER`; sağlayıcı başına glob model eşlemesi.
- DeepSeek native Anthropic Messages passthrough'u; SSE baytları aynen
  aktarılır; API anahtarı env veya yerel TOML'dan okunur.
- DeepSeek için belgelenmiş desteklenmeyen bloklar açık 400 hatası; güncel
  belgenin desteklediği user `text`/`file` document blokları geçirilir.
- OpenAI OAuth adaptöründe refresh, 401'de tek zorunlu yenileme denemesi,
  2xx dışı yanıtların güvenli hata dönüşümü.
- `/v1/models`: iki sağlayıcı, önekli native kimlikler ve Claude Code/Desktop
  keşif filtresine uyan sağlayıcı-önekli tam alias'lar; ilk sıra varsayılan
  sağlayıcının `claude-sonnet` alias'ı. 2 saniyelik OpenAI katalog bütçesi ve
  yedek katalog.
- Config dosyası her istekte taze okunur; varsayılan sağlayıcı restart olmadan
  değişir.

## Verification

`tests/test_providers.py` ve `tests/test_gateway.py`; final tam suite
71 passed, 1 skipped.
