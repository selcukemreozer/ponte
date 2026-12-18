# Claude Code CLI canlı doğrulaması

**Tarih:** 2026-12-18
**Claude Code:** 2.1.332
**Sağlayıcı:** OpenAI OAuth (`gw --openai`)
**Gateway:** `http://127.0.0.1:8787`
**Durum:** İki gerçek Claude Code çağrısı da başarılı.

## 1. Basit metin testi

Komut, geçici bir çalışma klasöründen Ponte sarmalayıcısıyla çalıştırıldı:

```bash
gw --openai -p \
  "Reply with exactly PONTE_GATEWAY_OK and nothing else." \
  --output-format json --max-turns 2 --no-session-persistence
```

Sonuç:

- çıkış kodu 0;
- `subtype: "success"`, `is_error: false`;
- `result: "PONTE_GATEWAY_OK"`;
- `num_turns: 1`, `stop_reason: "end_turn"`;
- Claude Code'un raporladığı model: `openai/claude-sonnet-5-5`.

Bu çağrı, sarmalayıcının `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` ve
`CLAUDE_CODE_ENABLE_GATEWAY_MODEL_DISCOVERY` değerlerini gerçekten Claude Code
alt sürecine aktardığını ve gateway üzerinden final yanıt alındığını gösterir.

## 2. Gerçek araç kullanımı testi

Geçici klasöre şu içerikli bir `hello.txt` yazıldı:

```text
PONTE_CLAUDE_READ_TOOL_7f3a9c2e
```

Ardından Claude Code'a dosyayı yalnızca `Read` aracıyla okuması istendi:

```bash
gw --openai -p \
  "Use the Read tool to read hello.txt in the current directory, then reply with the file content only. Do not use any other tool." \
  --allowedTools Read --output-format json --max-turns 5 --no-session-persistence
```

Sonuç:

- çıkış kodu 0;
- `subtype: "success"`, `is_error: false`;
- `result: "PONTE_CLAUDE_READ_TOOL_7f3a9c2e"` (dosya içeriğiyle birebir aynı);
- `num_turns: 2` — bir assistant tool-call turu ve bir final turu;
- `stop_reason: "end_turn"`, `permission_denials: []`;
- Claude Code'un raporladığı model: `openai/claude-sonnet-5-5`.

Gateway günlüğünde bu testin yolu şöyle görüldü:

```text
GET  /v1/models?limit=1000       200 OK
POST /v1/messages?beta=true      200 OK
POST /v1/messages?beta=true      200 OK
```

İlk POST, Claude Code'un `tool_use` çağrısını almak için yaptığı Messages
isteği; ikinci POST, aynı oturumda `tool_result` geri gönderilerek final
metnini almaya yönelik istektir. Böylece gerçek Claude Code istemcisinde
`tool_use` → `tool_result` → final yanıt akışı doğrulanmış oldu.

## Notlar

- Claude Code stderr'inde mevcut kullanıcı ortamından gelen iki uyarı vardı:
  claude.ai connector'larının auth kaynağı nedeniyle devre dışı kalması ve bir
  SessionEnd hook'unun `Hook cancelled` mesajı. Bunlar yanıtı veya tool
  akışını etkilemedi; gateway hataları değildir.
- DeepSeek yolu bu koşuda test edilmedi; ortamda `DEEPSEEK_API_KEY`
  tanımlı değil. Claude Code testi OpenAI OAuth sağlayıcısıyla yapıldı.
- Gateway test sonrasında `127.0.0.1:8787` üzerinde ayakta bırakıldı;
  `/healthz` `service: ponte`, `oauth_endpoints: verified` döndürüyor.
