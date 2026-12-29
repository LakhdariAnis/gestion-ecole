<div dir="rtl">

# التوقيت الأسبوعي للمدرسة الابتدائية

برنامج مجاني ينشئ التوقيت الأسبوعي لكل أفواج مدرستك وكل أساتذتها، جاهزا للطباعة.

<p align="center"><img src="docs/sheet.webp" width="800" alt="التوقيت الأسبوعي لفوج، كما يظهر في البرنامج"></p>

<p align="center"><a href="https://github.com/LakhdariAnis/gestion-ecole/releases/latest/download/gestion-ecole.zip"><img src="docs/download.webp" width="420" alt="تحميل البرنامج"></a></p>

<p align="center">Windows 10 أو 11 · حوالي 55 ميغابايت</p>

## كيف تشغل البرنامج؟

### 1. حمّل البرنامج

اضغط على الزر الأزرق «تحميل البرنامج». تجد الملف <bdi>gestion-ecole.zip</bdi> في مجلد «التنزيلات» (Téléchargements).

<p align="center"><img src="docs/step1.webp" width="600" alt="الملف gestion-ecole.zip في التنزيلات"></p>

### 2. أخرج المجلد من الملف المضغوط

انقر مرتين على الملف. تجد فيه مجلدا اسمه <bdi>gestion-ecole</bdi>: اسحبه إلى سطح المكتب وانتظر حتى ينتهي النسخ.

<p align="center"><img src="docs/step2.webp" width="600" alt="سحب المجلد gestion-ecole إلى سطح المكتب"></p>

### 3. افتح البرنامج

افتح المجلد من سطح المكتب، ثم انقر مرتين على «افتح البرنامج».

<p align="center"><img src="docs/step3.webp" width="600" alt="النقر مرتين على افتح البرنامج"></p>

يفتح البرنامج في المتصفح. تجد في المجلد نفسه «دليل الاستعمال».

## ظهرت نافذة زرقاء من Windows؟

يظهر هذا التنبيه لأن Windows لا يعرف البرنامج بعد. إذا حمّلته من هذه الصفحة، فافعل ما يلي:

1. اضغط على «مزيد من المعلومات».
2. اضغط على «تشغيل على أي حال».

<p align="center"><img src="docs/warning.webp" width="600" alt="النافذة الزرقاء: مزيد من المعلومات، ثم تشغيل على أي حال"></p>

قد تختلف الكلمات قليلا حسب لغة جهازك:

| | بالفرنسية | بالإنجليزية |
|---|---|---|
| أولا | <bdi>Informations complémentaires</bdi> | <bdi>More info</bdi> |
| ثم | <bdi>Exécuter quand même</bdi> | <bdi>Run anyway</bdi> |

## ماذا يفعل البرنامج؟

**يعرف مدرستك.** أدخل الأساتذة والأفواج والحجرات، أو استورد قائمة الأساتذة من Excel.

<p align="center"><img src="docs/teachers.webp" width="700" alt="قائمة الأساتذة"></p>

**ينشئ التوقيت بزر واحد.** يحترم الدوام الواحد والدوامين، والحجم الساعي، وأيام الراحة، والقواعد التي تختارها.

<p align="center"><img src="docs/made.webp" width="700" alt="تم إنشاء التوقيت"></p>

**يتركك تغيّر ما تريد.** اختر حصة، فيبين لك البرنامج أين يمكن نقلها. ثم اطبع الأوراق أو احفظها PDF أو Excel.

<p align="center"><img src="docs/move.webp" width="700" alt="نقل حصة: الأماكن الممكنة ملونة"></p>

## ماذا يحتاج؟

- جهاز فيه Windows 10 أو Windows 11، نسخة 64 بت.
- لا يحتاج إلى الإنترنت بعد التحميل. معلومات مدرستك تبقى في جهازك.

الأسماء في الصور خيالية.

## من طوّره؟

تطوير: <a href="https://github.com/LakhdariAnis"><bdi>Lakhdari Anis Charaf Eddine</bdi></a>

</div>

---

**For developers:** Python 3.13 and [uv](https://docs.astral.sh/uv/).

- Start: `uv run python -m ecole`
- Tests: `uv run python -m unittest`
- Windows zip: `uv run python tools/build_windows.py`
