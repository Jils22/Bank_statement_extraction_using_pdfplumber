# Setup and GitHub Instructions

## Setup

Create and activate a virtual environment, then install dependencies:

```bash
python -m venv .venv
# On PowerShell
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

## Quick GitHub Ready Steps

Initialize git, make the initial commit, and (optionally) push to a new GitHub repo:

```bash
git init
git add .
git commit -m "Initial commit"
# Create a repo on GitHub (via web or `gh repo create`) then add remote and push
git remote add origin <your-repo-url>
git branch -M main
git push -u origin main
```

Replace `<your-repo-url>` with the repository URL you create on GitHub.
