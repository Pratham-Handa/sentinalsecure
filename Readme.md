# 🛡️ SentinelSecure v1  
AI/ML Real-Time Network Intrusion Detection & Triage System  
🚨 Built for Redact Hackathon 2025 – CyberSecure Theme

---

## ⚡ Overview

Security teams receive too many alerts to manually triage.  
**SentinelSecure** provides an **automated first layer of defence**:

✔ Detects malicious vs. normal network traffic  
✔ High **Recall** — avoids missed attacks  
✔ Automated **security action suggestions**  
✔ Explainable AI (**why** it was flagged)  
✔ Blockchain-style hash-chained threat ledger  
✔ Cyberpunk SOC dashboard 🌐

---

## 🛠️ Tech Stack
- Streamlit UI
- ML Model trained on Network Intrusion Dataset
- XGBoost classifier
- SHAP-based interpretability
- In-memory blockchain log (SHA-256 chaining)

---

## 📈 Model Focus: Recall First

| Metric | Intrusion Class |
|--------|----------------|
| Recall | **98.73%** ← Most important |
| Precision | 80.18% |
| F1-Score | 88.49% |
| Accuracy | 80% |

> Fill in with numbers from your Jupyter training results.

Why Recall?  
Missed attacks = security breaches.  
False alerts = manageable.

---

## ⚙️ Run Instructions (Judging Guide)

### Run locally

Use Python 3.12. In Windows PowerShell, run these commands from the repository folder.

```powershell
py -3.12 -m venv venv
.\venv\Scripts\python.exe -m pip install -r requirements.txt
.\venv\Scripts\python.exe -m streamlit run app.py
```

Open [the local dashboard](http://localhost:8501) and enter the demo code `sentinel-sec-24`. The dashboard loads four synthetic flows by default. Choose a different module in the sidebar to inspect a single flow or compare how the model responds to changes.

### Deploy on Vercel

Vercel serves the Streamlit dashboard through the FastAPI entry point in `server.py`. Import the repository using the FastAPI preset or deploy with `npx vercel deploy --prod`. The threat ledger lasts for the viewer’s Streamlit session. Vercel can close and reconnect the session when the function reaches its configured duration.

The Python dependencies require [Vercel Large Functions](https://vercel.com/changelog/vercel-functions-can-now-be-up-to-5-gb-in-package-size). For an existing project, set `VERCEL_SUPPORT_LARGE_FUNCTIONS=1` if the build reports the standard bundle-size limit.

### Repository structure

```text
SentinelSecure
 ├── app.py                  # Streamlit cyberpunk dashboard UI
 ├── best_threshold.pkl      # Trained stacked intrusion classifier
 ├── explain.py              # Model feature explanations
 ├── ledger.py               # Hash-chained blockchain logger
 ├── demo_flows.csv          # Synthetic flows for the demo
 ├── requirements.txt
 └── Readme.md
```

🧩 Key Modules
Module	Purpose
Bulk Analysis	Analyze entire CSVs of network flows
Attack Playground	Investigate single events with XAI
What-If Attack Simulator	Modify features to trigger intrusion
Threat Ledger	Tamper-evident incident history

💎 Highlights for Judges
Working Prototype — full end-to-end demonstration

Automation of analyst decisions

Explainability — “why model thinks it’s an intrusion”

Blockchain — immutable audit trail

UX Design — professional SOC interface

⚡ Optimized for hackathon scoring — zero PPT, full live demo.

👥 Team
Team : Smart Coders
Members: Vinit (Leader) + Pratham + Saurav
