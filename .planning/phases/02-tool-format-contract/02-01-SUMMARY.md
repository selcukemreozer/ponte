# Phase 2 Summary: Tool-format contract

**Completed:** 2026-12-18
**Plan:** 02-01

## Delivered

- `tests/test_function_tools.py` ve `scripts/probe_tool_format.py`.
- Aynı `get_weather(city)` aracı canlı olarak `gpt-6.3-astra` ile iki biçimde
  denendi: top-level `type: "function"` ve `type: "namespace"` (`ponte`).
- Her iki istek HTTP 200 döndü, `get_weather {"city":"Istanbul"}` function_call
  üretti ve `function_call_output` sonrasında ayrı final metinleri oluşturdu.
- Ham SSE, istekler ve özetler `docs/probes/2026-12-18T150756Z/` altında
  sürümlendi; resmi kaynak ve sonuç tablosu `docs/tool-format-verification.md`
  içinde.
- Varsayılan çevirmen namespace biçiminde kaldı; namespace gateway hattı da
  `/v1/messages` üzerinden gerçek OAuth hesabıyla `tool_use` → `tool_result` →
  final metin olarak doğrulandı.

## Notes

- Top-level biçimi resmi "supported tools" listesinde değildi, fakat canlı
  API bu koşuda onu kabul etti. Belge/API farkı raporda açıkça kaydedildi.
- Bu koşuda reasoning çıktısı dönmedi; reasoning geri taşıma davranışı
  çevrimdışı testlerle doğrulanmıştır.
