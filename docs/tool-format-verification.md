# Function tool biçimi: araştırma ve probe durumu

**Tarih:** 2026-12-18
**Karar:** Ana OpenAI çevirmeni **namespace içinde function tool** biçimini
kullanır (`allcode` varsayılan ad alanı). Top-level biçim yalnızca probe ve
tanı amaçlı desteklenir.

## Resmi doküman bulguları

OpenAI'nin [Sign in with ChatGPT önizleme sınırları](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
sayfası, ChatGPT planıyla kullanılan Responses API için:

> “Supported tools: Group function/custom tools in namespaces or supply them
> through `additional_tools` input items.”

der ve üst düzey `programmatic_tool_calling` alanının kabul edilmediğini
belirtir. Ayrıca [Responses function calling kılavuzu](https://developers.openai.com/api/docs/guides/function-calling)
namespace şeklini şöyle tanımlar:

```json
{
  "type": "namespace",
  "name": "allcode",
  "description": "Client-side function tools provided by the AllCode gateway.",
  "tools": [
    {
      "type": "function",
      "name": "get_weather",
      "description": "Get the current weather for a city.",
      "parameters": {
        "type": "object",
        "properties": {"city": {"type": "string"}},
        "required": ["city"],
        "additionalProperties": false
      },
      "strict": false
    }
  ]
}
```

Bu nedenle çevirmenin varsayılanı `providers.openai.tool_format =
"namespace"` değeridir. `build_tools()` aynı Anthropic function tool'unu
karşılaştırma için `tool_format="top-level"` ile düz `type: "function"`
nesnesi olarak da üretebilir; probe bu iki biçimi ayrı ayrı gönderir.

## Beklenen dönüş şeması

Responses namespace function call örneği:

```json
{
  "type": "function_call",
  "id": "fc_…",
  "call_id": "call_…",
  "namespace": "allcode",
  "name": "get_weather",
  "arguments": "{\"city\":\"Istanbul\"}"
}
```

Gateway bunu Anthropic istemcisine `tool_use` bloğu olarak, `id` alanında
`call_id` kullanarak döndürür; namespace istemciye taşınmaz. İstemcinin
`tool_result.tool_use_id` değeri aynı `call_…` değeridir. Sonraki Responses
isteğine eklenen geri dönüş öğesi şudur:

```json
{
  "type": "function_call_output",
  "call_id": "call_…",
  "output": "{\"city\":\"Istanbul\",\"temperature_c\":22,\"condition\":\"sunny\"}"
}
```

Stateless ChatGPT-plan akışı için ilk yanıtın tamamı (`response.output`
öğeleri, varsa reasoning dahil) geri gönderilir; `store: false` ve
`stream: true` her iki istekte de zorunludur. Gateway, OpenAI reasoning
öğesini Anthropic `thinking` bloğunun opak `signature` alanında taşıyıp tool
sonucuyla birlikte geri gönderir.

## Çevrimdışı doğrulama (bu çalışma ortamında çalıştırıldı)

- `tests/test_function_tools.py`: top-level ve namespace istek şekilleri;
  namespace function call SSE olayları; `function_call_output` şeması;
  tek adımlı tool call → tool result → final answer sözleşmesi.
- `tests/test_streaming.py`: metin, tool call, reasoning, eksik/başarısız akış
  ve SSE bayt dönüşümü.
- `python scripts/probe_tool_format.py --dry-run`: iki istek gövdesini
  kimlik bilgisi veya ağ kullanmadan üretir.

Bu testler biçimin çevirmendeki uygulamasını doğrular; **OpenAI hesabına
karşı canlı başarıyı doğrulamaz.**

## Canlı probe durumu

**Canlı probe bu çalışma oturumunda çalıştırılmadı.** Bu makinede projeye ait
interaktif bir OpenAI OAuth oturumu yoktu; OAuth girişi kullanıcı hesabı ve
tarayıcı onayı gerektirir. Bu nedenle gerçek SSE olayları, top-level/namespace
başarı durumu ve canlı `function_call_output` yanıtı hakkında uydurma bir
sonuç yazılmadı.

Çalıştırmak için:

```bash
gw login openai
python scripts/probe_tool_format.py
```

Script:

1. kimlik bilgisini `~/.allcode/credentials.json` üzerinden yeniler (token
   dosyaya veya probe çıktısına yazılmaz);
2. `top-level` ve `namespace` için aynı `get_weather(city)` aracını ayrı ayrı
   `POST /v1/responses` istekleriyle dener;
3. ham SSE metnini, istek gövdesini, olay türlerini, `function_call` alanlarını,
   hata/eksik akış durumunu `probe-results/` altına kaydeder (Git tarafından
   izlenmez);
4. `function_call` dönen her biçim için `function_call_output` geri dönüşünü
   ikinci bir istekle dener ve final metni/hatayı kaydeder.

Çıktıda bakılacak ana tablo:

| Biçim | İlk HTTP | `function_call` | `namespace` alanı | Follow-up tamamlandı mı? |
|---|---|---|---|---|
| `top-level` | *(canlı koşu bekliyor)* | *(bekliyor)* | *(bekliyor)* | *(bekliyor)* |
| `namespace` | *(canlı koşu bekliyor)* | *(bekliyor)* | *(bekliyor)* | *(bekliyor)* |

Beklenti resmi önizleme notuna göre namespace biçiminin çalışması, top-level
biçiminin ise bu ChatGPT-plan rotasında reddedilmesidir; bu bir **beklenti**
olup canlı test sonucu değildir. Probe sonrası bu tablo ve gerekirse
`providers.openai.tool_format` ayarı güncellenmelidir.
