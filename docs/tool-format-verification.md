# Function tool biçimi: araştırma ve canlı probe sonucu

**Tarih:** 2026-12-18
**Canlı koşu:** 15:07:56Z–15:08:04Z (Europe/Istanbul 18:07–18:08)
**Model:** `gpt-6.3-astra` (hesabın canlı model kataloğundaki ilk model)
**Sonuç:** Aynı `get_weather(city)` aracı **hem top-level hem namespace**
biçiminde HTTP 200 döndü; ikisi de geçerli bir `function_call` üretti ve
`function_call_output` geri dönüşünden sonra final metnini tamamladı.

**Çevirmen kararı:** Ana OpenAI çevirmeni, resmi dokümanın önerdiği ve canlı
olarak da doğrulanan **namespace** biçimini varsayılan olarak kullanmaya devam
eder (`providers.openai.tool_format = "namespace"`, ad alanı `ponte`).
Top-level biçimi de çalıştığı için yapılandırma seçeneği olarak korunur; ana
gateway hattı canlı olarak namespace ile doğrulanmıştır.

## Resmi doküman bulguları

OpenAI'nin [Sign in with ChatGPT önizleme sınırları](https://developers.openai.com/siwc/token-sharing-open-source/preview-limitations)
sayfası, ChatGPT planıyla kullanılan Responses API için:

> “Supported tools: Group function/custom tools in namespaces or supply them
> through `additional_tools` input items.”

der. [Responses function calling kılavuzu](https://developers.openai.com/api/docs/guides/function-calling)
namespace şeklini şöyle tanımlar:

```json
{
  "type": "namespace",
  "name": "ponte",
  "description": "Client-side function tools provided by the Ponte gateway.",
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

Resmi belge top-level function tool'u desteklenen araçlar listesinde
saymıyor. Buna karşın bu canlı koşuda API, aşağıdaki tabloda gösterildiği
gibi doğrudan top-level biçimi de kabul etti. Bu nedenle belge ile gözlenen
API davranışı arasındaki fark kaydedilmiştir; taşınabilir varsayılan olarak
resmi dokümanla uyumlu namespace biçimi seçilmiştir.

## Canlı probe sonucu

OAuth girişi `ponte login openai` ile tamamlandıktan sonra
`python scripts/probe_tool_format.py` çalıştırıldı. Script iki biçim için
`store: false`, `stream: true` ve `tool_choice: "required"` ile ayrı Responses
istekleri gönderdi. İkinci istekte ilk yanıtın tamamı (`response.completed`
output öğeleri) ve `function_call_output` geri gönderildi.

| Biçim | İlk HTTP | `completed` | `function_call` | `namespace` alanı | Follow-up HTTP | Follow-up final metni |
|---|---|---|---|---|---|---|
| `top-level` | 200 | true | `get_weather {"city":"Istanbul"}` | yok | 200 | “Istanbul is currently sunny and 22°C (72°F). ☀️” |
| `namespace` | 200 | true | `get_weather {"city":"Istanbul"}` (`namespace: "ponte"`) | `"ponte"` | 200 | “Istanbul is currently sunny, with a temperature of 22°C.” |

Her iki biçimin ilk yanıtı da `function_call` durumuyla bitti; takip isteği
herhangi bir hata veya ek `function_call` olmadan `message` çıktısı üretti.
Ham kanıtlar bu depoda
[`docs/probes/2026-12-18T150756Z/`](probes/2026-12-18T150756Z/) altında
bulunur. Bunlar request JSON, ham SSE, ayrı ayrı summary ve birleşik summary
dosyalarıdır; kimlik bilgisi veya token içermez. Aynı dosyalar yerel olarak
gitignore'lu `probe-results/` klasöründe de vardır.

### Dönen SSE olayları

İlk (tool call) isteklerinin ikisinde de olay sırası aynıdır:

1. `response.created`
2. `response.in_progress`
3. `response.output_item.added` (`item.type = function_call`, `name = get_weather`)
4. `response.function_call_arguments.delta` × 6 (`{"city":"Istanbul"}` parçaları)
5. `response.function_call_arguments.done`
6. `response.output_item.done`
7. `response.metadata`
8. `response.completed`

Toplam 13 olay. Top-level yanıtında `function_call` öğesinde `namespace`
alanı yoktur. Namespace yanıtında hem `response.output_item.added` hem
`response.output_item.done` içindeki öğede `namespace: "ponte"` bulunur.
Çıkarılan gerçek çağrı:

```json
{
  "type": "function_call",
  "id": "fc_…",
  "call_id": "call_…",
  "name": "get_weather",
  "arguments": "{\"city\":\"Istanbul\"}"
}
```

Follow-up yanıtlarının olay sırası (namespace biçiminde delta sayısı 14,
top-level'da 15):

1. `response.created`
2. `response.in_progress`
3. `response.output_item.added` (`item.type = message`)
4. `response.content_part.added`
5. `response.output_text.delta` × 14/15
6. `response.metadata`
7. `response.output_text.done`
8. `response.content_part.done`
9. `response.output_item.done`
10. `response.completed` (`output` yalnızca `message`)

Bu koşuda `reasoning` çıkış öğesi dönmedi. Yine de probe istekleri
`include: ["reasoning.encrypted_content"]` gönderir; gateway reasoning
öğelerini Anthropic `thinking` imzasıyla geri taşıyacak şekilde test edilmiştir.

### `function_call_output` geri dönüş şeması

Probe, ilk yanıtın tüm output öğelerini koruyup `function_call_output`
öğesini `input` dizisinin sonuna ekledi. Gerçek şema:

```json
{
  "type": "function_call_output",
  "call_id": "call_…",
  "output": "{\"city\":\"Istanbul\",\"temperature_c\":22,\"condition\":\"sunny\"}"
}
```

- `call_id`, ilk yanıttaki `function_call.call_id` ile birebir aynıdır.
- `output`, tool sonucunu taşıyan bir JSON string'idir.
- Top-level geri dönüşü `call_3118182a0fe24383939ade67292bc21b`,
  namespace geri dönüşü `call_bb6cc813927343bca0b463a9be22e29b` kullanır.
- Takip isteğinde `tool_choice` kaldırılır; böylece model final metnini
  üretebilir. `store: false` ve `stream: true` her iki istekte de korunur.

## Ana çevirmenin canlı gateway doğrulaması

Varsayılan namespace ayarıyla `/v1/messages` uç noktası gerçek OAuth
kimliğiyle ayrıca denendi. İstek `openai/claude-sonnet-5-5` modelini
kullandı; eşleme onu canlı katalogda bulunan `gpt-6.2-sol` modeline götürdü.
Sonuç:

- İlk `POST /v1/messages` isteği: HTTP 200, `text/event-stream`,
  `stop_reason: "tool_use"`, `content_block_start` türü `tool_use`,
  `name: "get_weather"`, `input: {"city":"Istanbul"}`;
  `message_start` → 6 adet `input_json_delta` → `message_delta` →
  `message_stop`.
- Aynı oturumda `tool_result.tool_use_id` ile takip isteği: HTTP 200,
  `stop_reason: "end_turn"`, final metni:
  “It’s sunny and 22°C (72°F) in Istanbul.”
  Olay dizisi `message_start` → `content_block_start` → metin deltaları →
  `message_delta` → `message_stop`.

Bu, yalnızca ham Responses API probe'unu değil çevirmenin ve SSE durum
makinesinin gerçek hesapla çalıştığını da doğrular. Top-level biçim ham API
probe'unda doğrulandı; gateway hattında top-level için ayrıca canlı koşu
yapılmadı (biçim çevrimdışı testlerde kapsanır).

## Çevrimdışı doğrulama

- `tests/test_function_tools.py`: top-level ve namespace istek şekilleri;
  namespace function call SSE olayları; `function_call_output` şeması;
  tek adımlı tool call → tool result → final answer sözleşmesi.
- `tests/test_streaming.py`: metin, tool call, reasoning, eksik/başarısız akış
  ve SSE bayt dönüşümü.
- `tests/test_gateway.py`: gerçek OpenAI adaptörüyle mock HTTP üzerinden
  `/v1/messages` akışı.
- `python scripts/probe_tool_format.py --dry-run`: iki istek gövdesini
  kimlik bilgisi veya ağ kullanmadan üretir.

## Yeniden üretme

```bash
ponte login openai
python scripts/probe_tool_format.py
```

Script:

1. kimlik bilgisini `~/.ponte/credentials.json` üzerinden yeniler (token
   dosyaya veya probe çıktısına yazılmaz);
2. `top-level` ve `namespace` için aynı `get_weather(city)` aracını ayrı ayrı
   `POST /v1/responses` istekleriyle dener;
3. ham SSE metnini, istek gövdesini, olay türlerini, `function_call` alanlarını,
   hata/eksik akış durumunu `probe-results/` altına kaydeder;
4. `function_call` dönen her biçim için `function_call_output` geri dönüşünü
   ikinci bir istekle dener ve final metni/hatayı kaydeder.

Bu depodaki 2026-12-18 koşusunun çıktıları
[`docs/probes/2026-12-18T150756Z/`](probes/2026-12-18T150756Z/) altında
sürümlenmiştir. Yeni koşular varsayılan olarak gitignore'lu `probe-results/`
klasörüne yazılır.
