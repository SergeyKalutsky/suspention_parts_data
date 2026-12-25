# Ревизия сторон установки GS

Решения в базе не менялись. В таблицах указаны текущие статусы и рекомендации.

Источники в data/source — «Сводная запрос пневма исходник.xlsx» (Общий), «(已瘦身)Linyi Tianyi shock absorber  2026.3.2-1.xlsx» (Catelogue), «GS repair kits Quotation 0904.XLSX» (Invoice). Из Invoice взяты только коды, описания, фотографии и стороны. По A1 баллон, пыльник и хомут исключены из предложения.

У BMW один задний баллон Linyi Z2093 для двух сторон (Catelogue!B343:I343, J343 пусто). У Mercedes один передний Z2014 (B84:J84), для 4Matic выделен Z2071 (H85:I85). В сводной F205 и F240 пусты. Совпадающие фото Invoice!D71/D72 и D46/D47 не подтверждают одинаковую ориентацию штуцера относительно креплений.

В YOUKEY product catalogue-Air Spring1.xls, Sheet1!B30:E30 указан левый XLB3110FL, B31:E31 — правый XLB3110FR, оба без 4Matic. На обеих фотографиях D46/D47 видна надпись 3110FR. Связь с заказными кодами требует подтверждения YOUKEY.

## SHA2032 · Checked

Задний левый XLB3224 · Общий!B204:F204, Invoice!A71:E71. Сохранить раздельно.

### Assembly

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| 37106869047 | confirmed | Сохранить SHS2046 · X5 G05 | [BMW, задняя стойка слева](https://www.bmwpartsdeal.com/parts/bmw-air_spring_strut_rear_left-37106869047.html) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) · поз. 01, Catelogue!J338 |
| 37106869039 | confirmed | Сохранить SHS2046 · X7 G07 | [BMW, задняя стойка слева](https://www.bmwpartsdeal.com/parts/bmw-air_spring_strut_rear_left-37106869039.html) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) · поз. 01, Catelogue!J338 |

### Unlinked

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| 37106869037 | confirmed | Оставить без привязки. Проверить исполнение стойки по VIN и VDC | [BMW, задняя стойка слева](https://www.bmwpartsdeal.com/parts/bmw-air_spring_strut_rear_left-37106869037.html) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) |

### Aftermarket

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| MA-0000683 | confirmed | Сохранить для обеих сторон VDC HIGH | [Карточка MA-0000683](data-collection/Miessler%20Automotive/pages/article-MA-0000683-16a6ffb39e2e6ca6.json) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) |

## SHA2033 · Checked

Задний правый XLB3225 · Общий!B205:F205, Invoice!A72:E72. Сохранить раздельно.

### Assembly

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| 37106869048 | confirmed | Сохранить SHS2047 · X5 G05 | [BMW, задняя стойка справа](https://www.bmwpartsdeal.com/parts/bmw-air_spring_strut_rear_right-37106869048.html) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) · поз. 01, Catelogue!J337 |
| 37106869040 | confirmed | Сохранить SHS2047 · X7 G07 | [BMW, задняя стойка справа](https://www.bmwpartsdeal.com/parts/bmw-air_spring_strut_rear_right-37106869040.html) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) · поз. 01, Catelogue!J337 |

### Unlinked

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| 37106869038 | confirmed | Оставить без привязки. Проверить исполнение стойки по VIN и VDC | [BMW, задняя стойка справа](https://www.bmwpartsdeal.com/parts/bmw-air_spring_strut_rear_right-37106869038.html) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) |

### Aftermarket

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| MA-0000683 | confirmed | Сохранить для обеих сторон VDC HIGH | [Карточка MA-0000683](data-collection/Miessler%20Automotive/pages/article-MA-0000683-16a6ffb39e2e6ca6.json) · [Miessler VDC HIGH](https://www.miessler-automotive.com/BMW-X5-G05-X6-G06-X7-G07-air-spring-repair-kit-rear) |

## SHA2067 · без Checked

Передний левый XLB3194 · Общий!B239:F239, Invoice!A46:E46. Сохранить раздельно.

### Прямые OE

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| A2113205513 | candidate | Проверить для SHA2067 → SHS2093 слева | Catelogue!J84 · Catelogue!F73/J73 · [W211, поз. 30](https://merc.com.ua/ua/mercedes-benz/cat/originalniy-katalog/828c8953987384d81d11f07dd958ce6f) |
| A2113209313 | candidate | Проверить для SHA2067 → SHS2093 слева | Catelogue!J84 · Catelogue!F73/J73 |
| 2113206113 | candidate | Проверить для SHA2067 → SHS2093 слева | Catelogue!J84 · Catelogue!F73/J73 · [W211, поз. 30](https://merc.com.ua/ua/mercedes-benz/cat/originalniy-katalog/828c8953987384d81d11f07dd958ce6f) |
| A2113206113 | candidate | Проверить для SHA2067 → SHS2093 слева | Catelogue!J84 · Catelogue!F73/J73 · [W211, поз. 30](https://merc.com.ua/ua/mercedes-benz/cat/originalniy-katalog/828c8953987384d81d11f07dd958ce6f) |
| A211320551389 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| A211320551380 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| A211320611389 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| A211320611338 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 38 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| A211320611380 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| 211320611380 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| 211320611338 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 38 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| 211320551389 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| 211320611389 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| 211320551380 | candidate | Проверить для SHA2067 → SHS2093 слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F73/J73 |
| 2113209313 | candidate | Проверить для SHA2067 → SHS2093 слева | Catelogue!J84 · Catelogue!F73/J73 |
| A2113206013 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева | Catelogue!J84 · Catelogue!F74/J74 · [W211, поз. 30](https://merc.com.ua/ua/mercedes-benz/cat/originalniy-katalog/828c8953987384d81d11f07dd958ce6f) |
| A2113206213 | candidate | Отложить. Проверить применимость баллона к конкретной правой стойке | Catelogue!J84 · [только кросс Pro4Matic](https://pro4matic.com/en/kit-bellows-shock-absorbers-suspension/mercedes-benz-e-class-w211-front-right-air-strut-arnott-2113205213-strut-air-suspension/) |
| A2113205413 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева | Catelogue!J84 · Catelogue!F74/J74 · [W211, поз. 30](https://merc.com.ua/ua/mercedes-benz/cat/originalniy-katalog/828c8953987384d81d11f07dd958ce6f) |
| 2113205413 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева | Catelogue!J84 · Catelogue!F74/J74 · [W211, поз. 30](https://merc.com.ua/ua/mercedes-benz/cat/originalniy-katalog/828c8953987384d81d11f07dd958ce6f) |
| A2113209413 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева | Catelogue!J84 · Catelogue!F74/J74 |
| 2113206213 | candidate | Отложить. Проверить применимость баллона к конкретной правой стойке | Catelogue!J84 · [только кросс Pro4Matic](https://pro4matic.com/en/kit-bellows-shock-absorbers-suspension/mercedes-benz-e-class-w211-front-right-air-strut-arnott-2113205213-strut-air-suspension/) |
| 2113209413 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева | Catelogue!J84 · Catelogue!F74/J74 |
| 2113206013 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева | Catelogue!J84 · Catelogue!F74/J74 · [W211, поз. 30](https://merc.com.ua/ua/mercedes-benz/cat/originalniy-katalog/828c8953987384d81d11f07dd958ce6f) |
| A211320221328 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 28 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| 211320221328 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 28 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| A2113202213 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева | Catelogue!J84 · Catelogue!F74/J74 |
| A211320541389 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| A211320541380 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| A211320601389 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| A211320601338 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 38 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| A211320601380 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| 211320601380 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| 211320601338 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 38 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| 211320541389 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| 211320601389 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 89 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| 211320541380 | candidate | Проверить для SHA2068 → SHS2094 справа, не подтверждать слева · суффикс 80 не подтверждён по EPC | Catelogue!J84 · Catelogue!F74/J74 |
| A2113208413 | candidate | Отложить. Проверить применимость баллона к конкретной правой стойке | Catelogue!J84 · [Mercedes CLS AMG](https://www.originalteile.mercedes-benz.de/federbein-fuer-cls-55-amg-v8-kompressor-und-cls-63-amg/a2113208413) |
| A2113206413 | candidate | Отложить. Проверить применимость баллона к конкретной правой стойке | Catelogue!J84 · [Mercedes E AMG](https://www.originalteile.mercedes-benz.de/federbein-fuer-e-55-amg-und-e-63-amg/a2113206413) |

### Aftermarket

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| 71473 | candidate | Обе стороны. Проверить комплектность GS и исполнение амортизатора до подтверждения | [Карточка 71473](data-collection/aic/pages/71473.json) · [Dunlop](https://www.auto-doc.ie/dunlop-airsuspension/19258368) |
| 1212-01-9513 | candidate | Исключить для 2WD. Только 4Matic M005 с ADS 214 и 489 | [Карточка 1212-01-9513](data-collection/Miessler%20Automotive/pages/article-1212-01-9513-0cf2452272146b3f.html) · Brief Information, Общий!D239 |
| 172-01-6113 | candidate | Кандидат слева. Сверить верхнюю опору и штуцер | [Карточка 172-01-6113](data-collection/Miessler%20Automotive/pages/article-172-01-6113-1173a47da36fcc73.json) · [сторона и парный номер](https://www.autodoc.de/autoteile/oem/a211320611389) |

Для всех 38 строк J84 подтверждает заявление Linyi. J73 и J74 дают сторону по каталогу того же поставщика. Это не независимая проверка и не цепочка замен Mercedes. До сверки крепления баллона на штатной стойке оставить номера без привязки, не подтверждать как прямые OE.

## SHA2068 · без Checked

Передний правый XLB3195 · Общий!B240:F240, Invoice!A47:E47. Сохранить раздельно.

### Aftermarket

| Номер | Статус | Рекомендация | Основание |
|---|---|---|---|
| 71473 | candidate · архив | Обе стороны. Проверить комплектность GS и исполнение амортизатора до подтверждения | [Карточка 71473](data-collection/aic/pages/71473.json) · [Dunlop](https://www.auto-doc.ie/dunlop-airsuspension/19258368) |
| 1212-01-9513 | candidate · архив | Исключить для 2WD. Только 4Matic M005 с ADS 214 и 489 | [Карточка 1212-01-9513](data-collection/Miessler%20Automotive/pages/article-1212-01-9513-0cf2452272146b3f.html) · Brief Information, Общий!D240 |
| 173-01-6013 | candidate · архив | Кандидат справа. Сверить верхнюю опору и штуцер | [Карточка 173-01-6013](data-collection/Miessler%20Automotive/pages/article-173-01-6013-012762d5acd657aa.json) · [сторона и парный номер](https://www.autodoc.de/autoteile/oem/a2113205638) |

Активных OE и подтверждённых связей со стойками нет. Архивные кроссы автоматически не восстанавливать.