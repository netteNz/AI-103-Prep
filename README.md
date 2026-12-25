# AI-103 Labs

My Python experiments and study notes for **AI-103 — Developing AI Apps and Agents on Azure**. Each lab focuses on one task, the Azure services I chose, and how I verified the result.

## Lab checklist

- [ ] Deploy a model in Microsoft Foundry and call it from Python using Microsoft Entra ID.
- [ ] Compare two models on the same prompts for quality, latency, and token usage.
- [ ] Configure content filters and trace a request in Application Insights.
- [x] Build an agent that asks for approval before calling a tool. ([notes](week2/01-chart-analyst/notes.md))
- [ ] Compare keyword, vector, and hybrid search for a RAG application.
- [ ] Extract invoice fields and verify them against the source document.
- [ ] Generate image descriptions and answer questions about visual content.
- [ ] Redact sensitive text and translate spoken Spanish into English.

## Local setup

Use Python 3.13, the Azure CLI, and a personal Azure subscription. Run these commands in PowerShell from the repository root.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
az login
az account show --query name -o tsv
```

Confirm the active subscription before creating resources. Install each lab’s dependencies from its folder with `python -m pip install -r requirements.txt` if provided.

Use public or synthetic data. Keep `.env`, `.venv/`, and credentials out of Git. Delete billable resources when the labs that depend on them are complete.

## Microsoft resources

- [AI-103 study guide](https://learn.microsoft.com/en-us/credentials/certifications/resources/study-guides/ai-103)
- [Microsoft Foundry labs](https://microsoftlearning.github.io/mslearn-ai-studio/)
- [AI agent labs](https://microsoftlearning.github.io/mslearn-ai-agents/)
