# Canlı function-tool probe kanıtları

**Koşu:** 2026-12-18 15:07:56Z–15:08:04Z (Europe/Istanbul 18:07–18:08)
**Model:** `gpt-6.3-astra`
**Biçimler:** `top-level` ve `namespace` (`ponte`)
**Sonuç:** Her iki biçim HTTP 200, geçerli `function_call`, başarılı
`function_call_output` takibi ve final metni döndürdü.

## Dosyalar

Her biçim için:

- `*.request.json` — ilk Responses isteği (kimlik bilgisi yok);
- `*.sse.txt` — sunucudan dönen ham SSE olayları;
- `*.summary.json` — HTTP, olay türleri, `function_call` ve çıkarılan alanlar;
- `*.followup.request.json` — ilk yanıtın output öğelerini ve
  `function_call_output` öğesini taşıyan ikinci istek;
- `*.followup.sse.txt` — takip yanıtının ham SSE'si;
- `*.followup.summary.json` — takip yanıtının özeti;
- `*-combined-summary.json` — iki biçimin birleşik sonucu.

Ham isteklerde yalnızca `get_weather` şeması, Istanbul sorusu ve sahte hava
durumu sonucu vardır. Authorization başlıkları, token'lar veya hesap
bilgileri kaydedilmemiştir. Yorum ve ana çevirmen kararı için
[`docs/tool-format-verification.md`](../../tool-format-verification.md)
dosyasına bakın.
