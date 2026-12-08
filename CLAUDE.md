# safe-sql-mcp

Bu bir **güvenlik mühendisliği** projesidir. Güvenilmeyen (LLM tarafından üretilmiş) SQL'i
çalıştırır; her değişiklik bu varsayımla değerlendirilmelidir.

## Değişmez kurallar

- SQL doğrulamada **asla regex veya anahtar kelime kara listesi kullanılmaz**.
- Aşağıdaki katmanların tümü her zaman korunur. Biri diğerinin yerine geçmez:
  1. `sqlglot` AST doğrulaması (henüz yazılmadı)
  2. Veritabanı seviyesinde salt-okunur bağlantı
  3. Sorgu zaman aşımı
  4. Satır limiti
- Doğrulama izin listesiyle yapılır: açıkça izin verilmeyen her şey reddedilir.
- Güvenlik davranışını değiştiren her değişiklik, saldırıyı deneyen bir testle birlikte gelir.
- Bir testi geçirmek için hiçbir katman gevşetilmez.

## SQLite notları

`mode=ro` ve `PRAGMA query_only` tek başına yeterli değildir: `ATTACH` yeni dosya açabilir,
SQL ile `query_only` kapatılabilir ve `VACUUM INTO` diske dosya bırakabilir. Bu yüzden
`db.py` her sorguda yeni bağlantı açar ve bir `set_authorizer` izin listesi kurar.
İkisi de kaldırılmamalıdır.

## Komutlar

```bash
uv venv
uv pip install -e ".[dev]"
.venv/bin/python -m safe_sql_mcp.seed --force
.venv/bin/pytest -v
.venv/bin/ruff check .
.venv/bin/mypy
```
