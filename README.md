# 🌌 مركز الكون لوكلاء الـ AI (Universe Center for AI Agents)

<p align="center">
  <strong>منصة عامة قيد التطوير لاكتشاف وكلاء الذكاء الاصطناعي وتشغيلهم وربطهم بالتطبيقات عبر API موحدة.</strong>
</p>

<p align="center">
  <img alt="Python 3.12+" src="https://img.shields.io/badge/Python-3.12%2B-3776AB?logo=python&logoColor=white">
  <img alt="FastAPI" src="https://img.shields.io/badge/API-FastAPI-009688?logo=fastapi&logoColor=white">
  <img alt="Streamlit" src="https://img.shields.io/badge/Dashboard-Streamlit-FF4B4B?logo=streamlit&logoColor=white">
  <img alt="Security-first" src="https://img.shields.io/badge/Security-fail--closed-2E7D32?logo=github">
  <img alt="Status" src="https://img.shields.io/badge/Status-Active%20Development-orange">
</p>

**الحالة / Status:** تطوير نشط. يتضمن المشروع كتالوجًا عامًا وخادم FastAPI ولوحة Streamlit ونموذجًا محليًا أوليًا لقياس الاعتمادات والاستخدام. لا يوجد تحصيل أموال أو اشتراكات مدفوعة أو تحويل أرباح فعلي. لا تضع مفاتيح أو أسرارًا في Git، بما في ذلك المستودعات الخاصة. لم يُعتمد ترخيص لإعادة الاستخدام أو إعادة التوزيع بعد؛ الظهور العام وحده لا يمنح هذه الحقوق.

---

## العربية

### مقدمة

يهدف **مركز الكون لوكلاء الـ AI** إلى جمع وكلاء البرمجة والبحث والأتمتة وصناعة المحتوى والأنظمة متعددة الوكلاء في منصة واحدة، مع واجهات تشغيل وتكامل واضحة وضوابط تمنع تفعيل الأدوات أو اعتماد الوكلاء تلقائيًا.

### المميزات الرئيسية (Key Features)

- **تعدد مزودي النماذج:** بنية موحدة لـ OpenAI وGoogle Gemini وAnthropic Claude ونماذج Ollama المحلية. يمكن استخدام Demo Mode عند غياب اعتماد مزود حقيقي؛ لا تُضمّن المفاتيح في الشيفرة.
- **أدوات تنفيذية بضوابط:** بحث الويب، تحليل الملفات النصية والبرمجية وPDF، تنفيذ Python داخل Docker rootless معزول، وأدوات GitHub للقراءة. الأدوات متاحة بحسب سماح الوكيل وإعداد الخادم؛ تنفيذ الأكواد يتوقف بأمان إذا لم تتوفر بيئة العزل المطلوبة.
- **FastAPI موحد:** توثيق Swagger UI تلقائي على `/docs`. تشغيل Demo دون أدوات لا يتطلب مفتاح عميل؛ استخدام مزود حقيقي أو أداة يتطلب مفتاح عميل ورصيدًا محليًا وموافقة الوكيل.
- **لوحة Streamlit تفاعلية:** كتالوج وبحث وتصفية حسب الفئة، اختيار المزود والأدوات، أمثلة Python وcURL، وتحليل ملف مرفوع من الذاكرة ضمن حد 2 ميغابايت.
- **حوكمة وأمان:** مفاتيح العملاء تُعرض مرة واحدة ويُخزّن hash فقط، والوكلاء الجدد يبدأون بحالة `pending_review`. لا تُعرض ملفات `.env` أو قاعدة البيانات ضمن المستودع.

### اقتصاد المطورين وتقاسم الأرباح (Developer Marketplace & 80/20 Revenue Share)

يوفر المشروع **نموذجًا محليًا أوليًا** في SQLite لتسجيل العملاء والمفاتيح والاعتمادات وحجز الاستخدام وتسويته أو استرداده، مع نسبة محاسبية ثابتة 80% للمطور و20% للمنصة. يمكن للمطورين تقديم `agent_manifest.json` للمراجعة؛ لا يستطيع الملف اعتماد وكيله بنفسه. راجع [مسودة اتفاقية المطورين](DEVELOPER_AGREEMENT.md).

> **حدود مهمة:** لا توجد بوابة دفع أو اشتراكات متكررة أو تسوية مصرفية أو مدفوعات للمطورين. وحدة الاعتماد الواحدة تُعرض في الدفتر الداخلي بقيمة افتراضية مقدارها 0.01 دولار للحساب فقط، وليست سعرًا أو تحصيلًا ماليًا. نسبة 80/20 هنا قياس محاسبي محلي وليست وعدًا بالدفع أو اتفاقية نافذة.

### البدء السريع (Quick Start)

يتطلب Python 3.12 أو أحدث. أنشئ بيئة افتراضية وثبّت الاعتماديات:

```bash
git clone https://github.com/mhmdalhndsh597-alt/universe-ai-agents-hub-public.git
cd universe-ai-agents-hub-public
python -m venv .venv
# Linux/macOS:
source .venv/bin/activate
# Windows PowerShell:
# .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

انسخ `.env.example` إلى `.env` محليًا عند الحاجة، واحتفظ بالقيم الحقيقية في مدير أسرار أو متغيرات البيئة المحمية. **لا ترفع `.env` أو مفاتيح المزود أو مفاتيح الإدارة أو قاعدة SQLite إلى Git.** شغّل API واللوحة في نافذتين منفصلتين:

```bash
uvicorn api_server:app --host 127.0.0.1 --port 8000
```

```bash
streamlit run app.py
```

افتح رابط Streamlit الذي يظهر في الطرفية، وواجهة Swagger على `http://127.0.0.1:8000/docs`. التشغيل التجريبي متاح بلا مزود خارجي عند اختيار Demo ودون أدوات. لا تعرّض الخادم للإنترنت قبل تهيئة `HUB_ADMIN_KEY` القوي، ومفاتيح العملاء، وHTTPS وضوابط الوصول والتخزين الملائم للإنتاج.

### الاختبارات والفحوص

بعد تثبيت اعتماديات التطوير، شغّل:

```bash
pip install -r requirements-dev.txt
ruff check .
pytest -q
python -m unittest discover -s tests -v
python -m ai_agents_hub validate
python scripts/check_public_safety.py
```

يتحقق GitHub Actions من الاختبارات وجودة الشيفرة وسلامة الملفات قبل الدمج.

### المساهمة في المشروع (Contributing)

نرحب بمساهمات مطوري العالم في الشيفرة والتوثيق والاختبارات. ابدأ بقراءة [دليل المساهمة](CONTRIBUTING.md)، ثم افتح Issue أو Pull Request بنطاق واضح ونتائج الاختبارات. تخضع تغييرات الوكلاء للمراجعة، ولا تُرسل أسرارًا أو بيانات اعتماد داخل Issues أو Pull Requests.

### الأمان

اقرأ [سياسة الأمان](SECURITY.md) و[نموذج التهديد](docs/security-model.md). لا تحفظ الأسرار في أي مستودع، حتى لو كان خاصًا؛ استخدم Secrets أو مدير أسرار مناسبًا للنشر.

### مزامنة النسخة العامة والخاصة

تراجع النسخة الخاصة تحديثات `main` في المستودع العام كل 30 دقيقة. تُختبر الفروقات أولًا، ثم يُفتح Pull Request إلى النسخة الخاصة ويُدمج آليًا فقط بعد نجاح الفحوص؛ ملفات GitHub Actions الخاصة لا تُستبدل من النسخة العامة. لا تُزامن أسرار أو قيم إعدادات خاصة.

---

## English

### Introduction

**Universe Center for AI Agents** aims to bring coding, research, automation, content, and multi-agent workflows into one discoverable platform with a unified API and explicit safety controls.

### Key Features

- **Multiple model providers:** a common integration for OpenAI, Google Gemini, Anthropic Claude, and local Ollama models. Demo Mode is available when no real provider credential is configured; never put keys in source code.
- **Guarded tools:** web search, text/code/PDF analysis, Python execution in an isolated rootless Docker container, and read-only GitHub helpers. Availability depends on each agent's allowlist and server configuration; code execution fails closed if its sandbox is unavailable.
- **Unified FastAPI server:** automatic Swagger UI at `/docs`. A no-tool Demo run requires no customer key; real-provider or tool runs require a customer key, local credits, and an explicitly approved agent.
- **Interactive Streamlit dashboard:** catalog search and category filters, provider/tool selection, Python and cURL examples, and in-memory upload analysis with a 2 MB limit.
- **Governance and security:** customer keys are shown once and only their hash is stored; new agents start as `pending_review`. Environment files and the SQLite database are excluded from Git.

### Developer Marketplace & 80/20 Revenue Share

The project includes a **local SQLite prototype** for clients, hashed API keys, credits, usage reservation, settlement/refunds, and a fixed accounting attribution of 80% to the developer and 20% to the platform. Developers can submit an `agent_manifest.json` for review; a manifest cannot approve itself. See the [Draft Developer Agreement](DEVELOPER_AGREEMENT.md).

> **Important limits:** there is no payment gateway, recurring subscription billing, bank settlement, or developer payout. One credit is modeled internally as $0.01 for bookkeeping only; it is not a price or payment. The 80/20 figure is local accounting, not a payout promise or effective agreement.

### Quick Start

Requires Python 3.12 or newer:

```bash
git clone https://github.com/mhmdalhndsh597-alt/universe-ai-agents-hub-public.git
cd universe-ai-agents-hub-public
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

Copy `.env.example` to `.env` locally if needed. Keep real values in a secret manager or protected environment variables. **Never commit `.env`, provider/admin keys, customer keys, or the SQLite database.** Start the API and dashboard in separate terminals:

```bash
uvicorn api_server:app --host 127.0.0.1 --port 8000
```

```bash
streamlit run app.py
```

Open the Streamlit URL printed by the CLI and visit `http://127.0.0.1:8000/docs` for Swagger UI. Demo runs without tools do not call an external provider. Do not expose the service publicly until a strong `HUB_ADMIN_KEY`, customer-key handling, HTTPS, access controls, and production-grade storage are configured.

### Tests and Checks

After installing development dependencies, run:

```bash
pip install -r requirements-dev.txt
ruff check .
pytest -q
python -m unittest discover -s tests -v
python -m ai_agents_hub validate
python scripts/check_public_safety.py
```

GitHub Actions runs code-quality, test, registry, and public-safety checks before merge.

### Contributing

Contributions to code, documentation, and tests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md), then open an Issue or Pull Request with a clear scope and test results. Agent changes require review. Never put credentials or secrets in Issues or Pull Requests.

### Public/private sync

The private repository checks the public repository's `main` branch every 30 minutes. It tests each delta, opens a Pull Request into the private repository, and merges only after the candidate checks and trusted private CI pass. Private GitHub workflow definitions are preserved, and secrets or private configuration values are never mirrored.

### Security

Read [SECURITY.md](SECURITY.md) and the [security model](docs/security-model.md). Never store secrets in any repository, including private repositories; use protected GitHub Secrets or an appropriate deployment secret manager.
