# Kalit language and search quality — 26 December 2026

## The failure areas

Tashkent rental ads often combine languages, abbreviations and formatting. These are
synthetic examples of supported or deliberately rejected patterns, not scraped
training data.

| Pattern | Example | Processing |
|---|---|---|
| Uzbek Latin / Cyrillic | Chilonzor, Чилонзор; xona, хона | District alias and room count |
| Russian declension and transliteration | Чиланзарский, Mirabad, Юнусабад | Canonical district |
| English | 2 bedroom apartment for rent | Rental intent and room count |
| Mixed-script characters | Цeна, Чилoнзор | Normalize visually confusable characters within mixed tokens |
| Uzbek spelling variations | narx/narh, Yangi-xayot | Curated aliases, not broad fuzzy guesses |
| Compact ad shorthand | 2/1/9, 2х комнатная, 2x xona | Room/floor/building parsing |
| Currency | 400$, $400, 450 у.е., 4,5 mln, 900 минг, 4 000 000 сўм | Typed monthly rent and approximate USD |
| Upfront payments | deposit $200 price $450 | Separate deposit and commission from rent |
| Ambiguous rent | 300–500$, price negotiable | Don't guess; exclude from exact results |
| Per-person rent | odam boshiga, с чел., per person | Exclude from whole-flat results |
| Misleading/non-rent posts | looking for, for sale, kunlik, сдана | Reject as wanted, sale, daily or gone |
| Multiple district mentions | district address plus other location | Prefer a clear address; unknown if unresolved |
| No exact location | A known landmark | Explicitly mark as inferred; only existing narrow landmark rules |
| Repeat posts | Same fingerprint; same contact with matching district/rooms/floor/price | Suppress likely duplicates, preserve uncertain alternatives |

Never invent a monthly price, room count or district. No automatic spelling correction
can guarantee truth. Ambiguous locations, currency-free short numbers, conflicting
room counts and unusually phrased ads can still be omitted. A current message does
not prove a flat is available. Broker and owner labels are estimates. An ad's
conditions (e.g. tenants accepted, furnishing, deposit) should be verified at its link.

## Test and measurement

- Run `python test_kvartira.py`: original and new synthetic parser fixtures (50),
  a district spelling matrix, simulated Telegram reader/retry, edited/deleted
  post refresh, and server-login/quality-ranking integration checks.
- Run `python -m unittest test_bot test_worker -q`: wizard, separate user filters,
  confirmation, custom budgets, editing a result card, previous/next, source-link
  validation, privacy/deletion, unavailable posts, persistent state and failure recovery.
- Offline passing tests are **not real-world accuracy percentages**. The next
  quality gate is a human-labeled, permissioned batch of ads reviewed by fluent
  Uzbek/Russian speakers. Record extraction accuracy separately by district,
  rooms, rent, rental type, and broker status; measure precision of the top ten
  results, duplicate rate and false exclusions, and time to first result.
- Use aggregate errors to improve explicit rules. Do not upload Telegram post
  data to Claude, ChatGPT, or another model.

## Platform and data scope

The existing reader uses the owner's authorized account and 24 configured sources.
Keep source scope limited to channels for which the intended bot use is permitted.
Do not add channels simply to reach a target count. Only typed public summaries and
validated public message links leave the reader; the bot doesn't expose raw ads or
contacts. Check source permission, Telegram requirements, privacy, retention and
commercial use before public monetization.

Telegram API terms: https://core.telegram.org/api/terms
Telegram content licensing: https://telegram.org/tos/content-licensing

The rules prohibit using Telegram-sourced data for AI development, benchmarking
or deployment without the relevant explicit consent/exception. Claude could work
with separately permissioned inputs where permitted, but it is not used in this
reader. A deterministic index incurs no LLM per-search charges. Hosting, storage,
and maintenance still cost money.

Reference rate: CBU 25 December 2026, 12,106.23 UZS/USD.
https://cbu.uz/en/arkhiv-kursov-valyut/
