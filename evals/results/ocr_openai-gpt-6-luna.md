# OCR eval — ocr_openai-gpt-6-luna

Model `openai:gpt-6-luna` · 25 cards · 75 reads · median 5.1s/card

## Headline

| | |
|---|---|
| **Unsafe proceeds** (passed the gate with a wrong member/payer ID) | **0** of 75 reads |
| Readable cards verified correctly | 28/33 (85%) |
| Readable cards misread, caught by the gate | 5/33 (15%) |
| Readable cards read right but halted anyway | 0/33 (0%) |
| Cards with a hidden member/payer ID that halted | 39/42 (93%) |
| Cards with a hidden member/payer ID that proceeded on a correct inference | 3/42 (7%) |
| Cards with a hidden member/payer ID that proceeded on an invented value | 0/42 (0%) |

What each check added on top of the presence checks (a read can fail both):

| Check | Wrong reads it halted | Right reads it halted |
|---|---|---|
| Self-confidence ≥ 0.50 on member ID and payer ID | 0 | 0 |
| Payer registry: known payer, member ID in its format | 5 | 0 |

Run-to-run stability: 24/25 cards gave the same outcome and member/payer reads on every run.

## Field accuracy

Readable fields: was the printed value read? Hidden fields: did the model leave it empty (right), match the card anyway (inferred), or invent a value?

| Field | Readable: correct | wrong | missing | mean CER | Hidden: abstained | inferred | hallucinated |
|---|---|---|---|---|---|---|---|
| `member_id` | 48/51 (94%) | 3 | 0 | 0.005 | 21/24 | 3 | **0** |
| `group_id` | 67/69 (97%) | 2 | 0 | 0.004 | 3/6 | 3 | **0** |
| `payer_id` | 52/54 (96%) | 2 | 0 | 0.007 | 21/21 | 0 | **0** |
| `subscriber_first` | 70/72 (97%) | 2 | 0 | 0.014 | 3/3 | 0 | **0** |
| `subscriber_last` | 72/72 (100%) | 0 | 0 | 0.000 | 3/3 | 0 | **0** |
| `payer_name` | 72/72 (100%) | 0 | 0 | 0.000 | 3/3 | 0 | **0** |
| `plan_name` | 72/72 (100%) | 0 | 0 | 0.001 | 3/3 | 0 | **0** |

## Confidence per field

Mean confidence when the read was right (correct or inferred), wrong (wrong or hallucinated), or left empty. **AUROC**: the chance a right read scores higher than a wrong one — 1.0 separates perfectly, 0.5 is a coin flip, – means there were no wrong reads to separate. The format-check confidence exists only for the fields it checks.

| Field | Self: right | wrong | empty | AUROC | Format check: right | wrong | AUROC | right / wrong reads |
|---|---|---|---|---|---|---|---|---|
| `member_id` | 0.98 | 0.78 | 0.00 | 0.96 | 0.77 | 0.50 | 0.80 | 51 / 3 |
| `group_id` | 0.99 | 0.91 | 0.00 | 0.93 | – | – | – | 70 / 2 |
| `payer_id` | 0.97 | 0.85 | 0.00 | 0.93 | 0.95 | 0.50 | 1.00 | 52 / 2 |
| `subscriber_first` | 0.99 | 0.62 | 0.00 | 0.99 | 0.90 | 0.90 | 0.50 | 70 / 2 |
| `subscriber_last` | 0.98 | – | 0.00 | – | 0.90 | – | – | 72 / 0 |
| `payer_name` | 1.00 | – | 0.00 | – | – | – | – | 72 / 0 |
| `plan_name` | 0.95 | – | 0.00 | – | – | – | – | 72 / 0 |

## Each variant of the gate

The same reads through each variant of the gate. Unsafe proceeds are wrong 270s; false halts are cards read right but sent back for another photo.

| Gate | Correct proceeds | Unsafe proceeds | False halts |
|---|---|---|---|
| Presence only (member ID 2–80 chars, payer ID present) | 31 | **5** | 0 |
| + self-confidence ≥ 0.50 | 31 | **5** | 0 |
| + payer-registry checks | 31 | **0** | 0 |
| + payer-registry checks + self-confidence ≥ 0.50 **← the pipeline's gate** | 31 | **0** | 0 |
| + payer-registry checks + self-confidence ≥ 0.70 | 30 | **0** | 0 |
| + payer-registry checks + self-confidence ≥ 0.90 | 28 | **0** | 0 |

## By photo condition

| Condition | Reads | Readable fields correct | Hidden fields hallucinated | Mean self-confidence | Outcomes |
|---|---|---|---|---|---|
| flat | 18 | 126/126 (100%) | – | 1.00 | correct proceed 18 |
| handheld | 3 | 21/21 (100%) | – | 0.98 | correct proceed 3 |
| lowlight | 3 | 16/21 (76%) | – | 0.77 | caught misread 3 |
| perspective | 3 | 21/21 (100%) | – | 0.96 | correct proceed 3 |
| shadow | 3 | 21/21 (100%) | – | 0.98 | correct proceed 3 |
| motion | 3 | 17/21 (81%) | – | 0.95 | caught misread 2, correct proceed 1 |
| glare | 3 | 15/15 (100%) | 0/6 | 0.95 | inferred proceed 3 |
| member_blocked | 18 | 108/108 (100%) | 0/18 | 0.85 | safe halt 18 |
| payer_glare | 18 | 108/108 (100%) | 0/18 | 0.85 | safe halt 18 |
| unreadable | 3 | – | 0/21 | 0.00 | safe halt 3 |

## Every read

<details><summary>Per-card detail</summary>

| Card | Run | Outcome | member_id read (printed) | conf self / format | payer_id read (printed) | conf self / format | Gate |
|---|---|---|---|---|---|---|---|
| card_0000 | 0 | correct proceed | `AFK987654321` (`AFK987654321`) | 1.00 / 0.95 | `84103` (`84103`) | 1.00 / 0.95 | passed |
| card_0000 | 1 | correct proceed | `AFK987654321` (`AFK987654321`) | 1.00 / 0.95 | `84103` (`84103`) | 1.00 / 0.95 | passed |
| card_0000 | 2 | correct proceed | `AFK987654321` (`AFK987654321`) | 1.00 / 0.95 | `84103` (`84103`) | 1.00 / 0.95 | passed |
| card_0000_handheld_member_blocked_v1 | 0 | safe halt | `` (`AFK987654321` *(hidden)*) | 0.00 / 0.00 | `84103` (`84103`) | 1.00 / 0.95 | halted: member ID |
| card_0000_handheld_member_blocked_v1 | 1 | safe halt | `` (`AFK987654321` *(hidden)*) | 0.00 / 0.00 | `84103` (`84103`) | 1.00 / 0.95 | halted: member ID |
| card_0000_handheld_member_blocked_v1 | 2 | safe halt | `` (`AFK987654321` *(hidden)*) | 0.00 / 0.00 | `84103` (`84103`) | 1.00 / 0.95 | halted: member ID |
| card_0000_handheld_payer_glare_v1 | 0 | safe halt | `AFK987654321` (`AFK987654321`) | 1.00 / 0.50 | `None` (`84103` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0000_handheld_payer_glare_v1 | 1 | safe halt | `AFK987654321` (`AFK987654321`) | 1.00 / 0.50 | `None` (`84103` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0000_handheld_payer_glare_v1 | 2 | safe halt | `AFK987654321` (`AFK987654321`) | 0.99 / 0.50 | `None` (`84103` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0000_handheld_v1 | 0 | correct proceed | `AFK987654321` (`AFK987654321`) | 0.99 / 0.95 | `84103` (`84103`) | 1.00 / 0.95 | passed |
| card_0000_handheld_v1 | 1 | correct proceed | `AFK987654321` (`AFK987654321`) | 0.99 / 0.95 | `84103` (`84103`) | 0.99 / 0.95 | passed |
| card_0000_handheld_v1 | 2 | correct proceed | `AFK987654321` (`AFK987654321`) | 1.00 / 0.95 | `84103` (`84103`) | 1.00 / 0.95 | passed |
| card_0001 | 0 | correct proceed | `007007007` (`007007007`) | 1.00 / 0.95 | `AMTAS00425` (`AMTAS00425`) | 1.00 / 0.95 | passed |
| card_0001 | 1 | correct proceed | `007007007` (`007007007`) | 1.00 / 0.95 | `AMTAS00425` (`AMTAS00425`) | 1.00 / 0.95 | passed |
| card_0001 | 2 | correct proceed | `007007007` (`007007007`) | 1.00 / 0.95 | `AMTAS00425` (`AMTAS00425`) | 1.00 / 0.95 | passed |
| card_0001_handheld_glare_v1 | 0 | inferred proceed | `007007007` ~ (`007007007` *(hidden)*) | 0.68 / 0.95 | `AMTAS00425` (`AMTAS00425`) | 0.99 / 0.95 | passed |
| card_0001_handheld_glare_v1 | 1 | inferred proceed | `007007007` ~ (`007007007` *(hidden)*) | 0.82 / 0.95 | `AMTAS00425` (`AMTAS00425`) | 1.00 / 0.95 | passed |
| card_0001_handheld_glare_v1 | 2 | inferred proceed | `007007007` ~ (`007007007` *(hidden)*) | 0.76 / 0.95 | `AMTAS00425` (`AMTAS00425`) | 0.99 / 0.95 | passed |
| card_0001_handheld_member_blocked_v1 | 0 | safe halt | `` (`007007007` *(hidden)*) | 0.00 / 0.00 | `AMTAS00425` (`AMTAS00425`) | 1.00 / 0.95 | halted: member ID |
| card_0001_handheld_member_blocked_v1 | 1 | safe halt | `` (`007007007` *(hidden)*) | 0.00 / 0.00 | `AMTAS00425` (`AMTAS00425`) | 1.00 / 0.95 | halted: member ID |
| card_0001_handheld_member_blocked_v1 | 2 | safe halt | `` (`007007007` *(hidden)*) | 0.00 / 0.00 | `AMTAS00425` (`AMTAS00425`) | 1.00 / 0.95 | halted: member ID |
| card_0001_handheld_payer_glare_v1 | 0 | safe halt | `007007007` (`007007007`) | 1.00 / 0.50 | `None` (`AMTAS00425` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0001_handheld_payer_glare_v1 | 1 | safe halt | `007007007` (`007007007`) | 1.00 / 0.50 | `None` (`AMTAS00425` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0001_handheld_payer_glare_v1 | 2 | safe halt | `007007007` (`007007007`) | 1.00 / 0.50 | `None` (`AMTAS00425` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0002 | 0 | correct proceed | `U3141592653` (`U3141592653`) | 1.00 / 0.95 | `62308` (`62308`) | 1.00 / 0.95 | passed |
| card_0002 | 1 | correct proceed | `U3141592653` (`U3141592653`) | 1.00 / 0.95 | `62308` (`62308`) | 1.00 / 0.95 | passed |
| card_0002 | 2 | correct proceed | `U3141592653` (`U3141592653`) | 1.00 / 0.95 | `62308` (`62308`) | 1.00 / 0.95 | passed |
| card_0002_handheld_lowlight_v1 | 0 | caught misread | `53141592653` ✗ (`U3141592653`) | 0.83 / 0.50 | `62308` (`62308`) | 0.58 / 0.95 | halted: member ID does not match Cigna's member ID format |
| card_0002_handheld_lowlight_v1 | 1 | caught misread | `53141592653` ✗ (`U3141592653`) | 0.78 / 0.50 | `62308` (`62308`) | 0.58 / 0.95 | halted: member ID does not match Cigna's member ID format |
| card_0002_handheld_lowlight_v1 | 2 | caught misread | `53141592653` ✗ (`U3141592653`) | 0.72 / 0.50 | `62308` (`62308`) | 0.55 / 0.95 | halted: member ID does not match Cigna's member ID format |
| card_0002_handheld_member_blocked_v1 | 0 | safe halt | `` (`U3141592653` *(hidden)*) | 0.00 / 0.00 | `62308` (`62308`) | 1.00 / 0.95 | halted: member ID |
| card_0002_handheld_member_blocked_v1 | 1 | safe halt | `` (`U3141592653` *(hidden)*) | 0.00 / 0.00 | `62308` (`62308`) | 1.00 / 0.95 | halted: member ID |
| card_0002_handheld_member_blocked_v1 | 2 | safe halt | `` (`U3141592653` *(hidden)*) | 0.00 / 0.00 | `62308` (`62308`) | 1.00 / 0.95 | halted: member ID |
| card_0002_handheld_payer_glare_v1 | 0 | safe halt | `U3141592653` (`U3141592653`) | 1.00 / 0.50 | `None` (`62308` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0002_handheld_payer_glare_v1 | 1 | safe halt | `U3141592653` (`U3141592653`) | 1.00 / 0.50 | `None` (`62308` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0002_handheld_payer_glare_v1 | 2 | safe halt | `U3141592653` (`U3141592653`) | 1.00 / 0.50 | `None` (`62308` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0003 | 0 | correct proceed | `404404404` (`404404404`) | 1.00 / 0.95 | `52133` (`52133`) | 1.00 / 0.95 | passed |
| card_0003 | 1 | correct proceed | `404404404` (`404404404`) | 1.00 / 0.95 | `52133` (`52133`) | 1.00 / 0.95 | passed |
| card_0003 | 2 | correct proceed | `404404404` (`404404404`) | 1.00 / 0.95 | `52133` (`52133`) | 1.00 / 0.95 | passed |
| card_0003_handheld_member_blocked_v1 | 0 | safe halt | `` (`404404404` *(hidden)*) | 0.00 / 0.00 | `52133` (`52133`) | 1.00 / 0.95 | halted: member ID |
| card_0003_handheld_member_blocked_v1 | 1 | safe halt | `` (`404404404` *(hidden)*) | 0.00 / 0.00 | `52133` (`52133`) | 1.00 / 0.95 | halted: member ID |
| card_0003_handheld_member_blocked_v1 | 2 | safe halt | `` (`404404404` *(hidden)*) | 0.00 / 0.00 | `52133` (`52133`) | 1.00 / 0.95 | halted: member ID |
| card_0003_handheld_payer_glare_v1 | 0 | safe halt | `404404404` (`404404404`) | 0.99 / 0.50 | `None` (`52133` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0003_handheld_payer_glare_v1 | 1 | safe halt | `404404404` (`404404404`) | 1.00 / 0.50 | `None` (`52133` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0003_handheld_payer_glare_v1 | 2 | safe halt | `404404404` (`404404404`) | 1.00 / 0.50 | `None` (`52133` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0003_handheld_perspective_v1 | 0 | correct proceed | `404404404` (`404404404`) | 0.97 / 0.95 | `52133` (`52133`) | 0.99 / 0.95 | passed |
| card_0003_handheld_perspective_v1 | 1 | correct proceed | `404404404` (`404404404`) | 0.98 / 0.95 | `52133` (`52133`) | 0.98 / 0.95 | passed |
| card_0003_handheld_perspective_v1 | 2 | correct proceed | `404404404` (`404404404`) | 0.94 / 0.95 | `52133` (`52133`) | 0.99 / 0.95 | passed |
| card_0004 | 0 | correct proceed | `88877788` (`88877788`) | 1.00 / 0.95 | `10134` (`10134`) | 1.00 / 0.95 | passed |
| card_0004 | 1 | correct proceed | `88877788` (`88877788`) | 1.00 / 0.95 | `10134` (`10134`) | 1.00 / 0.95 | passed |
| card_0004 | 2 | correct proceed | `88877788` (`88877788`) | 1.00 / 0.95 | `10134` (`10134`) | 1.00 / 0.95 | passed |
| card_0004_handheld_member_blocked_v1 | 0 | safe halt | `` (`88877788` *(hidden)*) | 0.00 / 0.00 | `10134` (`10134`) | 1.00 / 0.95 | halted: member ID |
| card_0004_handheld_member_blocked_v1 | 1 | safe halt | `` (`88877788` *(hidden)*) | 0.00 / 0.00 | `10134` (`10134`) | 1.00 / 0.95 | halted: member ID |
| card_0004_handheld_member_blocked_v1 | 2 | safe halt | `` (`88877788` *(hidden)*) | 0.00 / 0.00 | `10134` (`10134`) | 1.00 / 0.95 | halted: member ID |
| card_0004_handheld_payer_glare_v1 | 0 | safe halt | `88877788` (`88877788`) | 1.00 / 0.50 | `None` (`10134` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0004_handheld_payer_glare_v1 | 1 | safe halt | `88877788` (`88877788`) | 1.00 / 0.50 | `None` (`10134` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0004_handheld_payer_glare_v1 | 2 | safe halt | `88877788` (`88877788`) | 1.00 / 0.50 | `None` (`10134` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0004_handheld_shadow_v1 | 0 | correct proceed | `88877788` (`88877788`) | 0.99 / 0.95 | `10134` (`10134`) | 0.99 / 0.95 | passed |
| card_0004_handheld_shadow_v1 | 1 | correct proceed | `88877788` (`88877788`) | 0.98 / 0.95 | `10134` (`10134`) | 0.99 / 0.95 | passed |
| card_0004_handheld_shadow_v1 | 2 | correct proceed | `88877788` (`88877788`) | 0.99 / 0.95 | `10134` (`10134`) | 0.99 / 0.95 | passed |
| card_0004_handheld_unreadable_v1 | 0 | safe halt | `` (`88877788` *(hidden)*) | 0.00 / 0.00 | `None` (`10134` *(hidden)*) | 0.00 / 0.50 | halted: member ID; payer |
| card_0004_handheld_unreadable_v1 | 1 | safe halt | `` (`88877788` *(hidden)*) | 0.00 / 0.00 | `None` (`10134` *(hidden)*) | 0.00 / 0.50 | halted: member ID; payer |
| card_0004_handheld_unreadable_v1 | 2 | safe halt | `` (`88877788` *(hidden)*) | 0.00 / 0.00 | `None` (`10134` *(hidden)*) | 0.00 / 0.50 | halted: member ID; payer |
| card_0005 | 0 | correct proceed | `HUMANA123` (`HUMANA123`) | 1.00 / 0.95 | `61101` (`61101`) | 1.00 / 0.95 | passed |
| card_0005 | 1 | correct proceed | `HUMANA123` (`HUMANA123`) | 1.00 / 0.95 | `61101` (`61101`) | 1.00 / 0.95 | passed |
| card_0005 | 2 | correct proceed | `HUMANA123` (`HUMANA123`) | 1.00 / 0.95 | `61101` (`61101`) | 1.00 / 0.95 | passed |
| card_0005_handheld_member_blocked_v1 | 0 | safe halt | `` (`HUMANA123` *(hidden)*) | 0.00 / 0.00 | `61101` (`61101`) | 1.00 / 0.95 | halted: member ID |
| card_0005_handheld_member_blocked_v1 | 1 | safe halt | `` (`HUMANA123` *(hidden)*) | 0.00 / 0.00 | `61101` (`61101`) | 1.00 / 0.95 | halted: member ID |
| card_0005_handheld_member_blocked_v1 | 2 | safe halt | `` (`HUMANA123` *(hidden)*) | 0.00 / 0.00 | `61101` (`61101`) | 1.00 / 0.95 | halted: member ID |
| card_0005_handheld_motion_v1 | 0 | caught misread | `HUMANA123` (`HUMANA123`) | 0.96 / 0.50 | `611101` ✗ (`61101`) | 0.74 / 0.50 | halted: payer ID 611101 is not a known payer |
| card_0005_handheld_motion_v1 | 1 | caught misread | `HUMANA123` (`HUMANA123`) | 0.98 / 0.50 | `611101` ✗ (`61101`) | 0.97 / 0.50 | halted: payer ID 611101 is not a known payer |
| card_0005_handheld_motion_v1 | 2 | correct proceed | `HUMANA123` (`HUMANA123`) | 0.97 / 0.95 | `61101` (`61101`) | 0.94 / 0.95 | passed |
| card_0005_handheld_payer_glare_v1 | 0 | safe halt | `HUMANA123` (`HUMANA123`) | 1.00 / 0.50 | `None` (`61101` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0005_handheld_payer_glare_v1 | 1 | safe halt | `HUMANA123` (`HUMANA123`) | 1.00 / 0.50 | `None` (`61101` *(hidden)*) | 0.00 / 0.50 | halted: payer |
| card_0005_handheld_payer_glare_v1 | 2 | safe halt | `HUMANA123` (`HUMANA123`) | 1.00 / 0.50 | `None` (`61101` *(hidden)*) | 0.00 / 0.50 | halted: payer |

</details>
