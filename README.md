# Sem4-DBMS-Project

This repository contains a frontend and backend for the DBMS project.

## Contribution Workflow (Detailed)

Follow this exact flow when you want to contribute:

1. **Fork the repository**

Create your own copy of the project on GitHub by clicking the Fork button.

Why this matters:
- You should not push directly to the original repository.
- Your fork is your personal workspace for making and testing changes.

2. **Clone your fork**

Clone your fork to your local machine using the URL of your forked repo:

```bash
git clone https://github.com/<your-username>/<your-fork-repo>.git
cd <your-fork-repo>
```

Why this matters:
- Cloning downloads the full repository and history to your local system.
- Running cd into the project ensures all next commands run in the correct folder.

3. **Create a new branch**

Create a branch before making any changes:

```bash
git checkout -b feature/<short-description>
```

Examples:
- feature/login-api
- fix/student-table-bug
- docs/update-readme

Why this matters:
- Keeps your work isolated from main.
- Makes code review and pull requests focused and easy to understand.
- Lets you work on multiple features independently.

4. **Add and commit your changes**

After editing files, check what changed:

```bash
git status
```

Stage files:

```bash
git add .
```

Create a clear commit message:

```bash
git commit -m "Add: user authentication API"
```

Commit message tips:
- Use present tense.
- Keep it specific.
- One commit should represent one logical change.

5. **Push your branch to your fork**

```bash
git push origin feature/<short-description>
```

Why this matters:
- This uploads your local branch to GitHub so it can be reviewed.

6. **Create a Pull Request (PR)**

Open your fork on GitHub. You will usually see a prompt to Compare & pull request.

PR checklist:
- Base repository: original project repo
- Base branch: main (or the target branch used by maintainers)
- Compare branch: your feature branch
- Add a clear PR title and description
- Describe what changed, why, and how it was tested

Why this matters:
- A PR is the formal way to request your changes be merged.
- It enables discussion, code review, and quality checks.

---

## Project Setup After Cloning and Creating a Branch

Run these steps immediately after cloning and creating a branch.

### MongoDB Installation (Linux & Windows)

Skip this if you are using the included Dev Container (MongoDB 9.0 and `mongosh` are pre-installed and started automatically on `127.0.0.1:27017`).

#### Linux (Ubuntu / Debian)

1. Import the MongoDB GPG key and add the official MongoDB apt repository (replace `noble` with your distro codename, e.g. `jammy` for Ubuntu 22.04 or `trixie` for Debian 13, using `debian` instead of `ubuntu` on Debian):

```bash
sudo apt-get update && sudo apt-get install -y curl gnupg
curl -fsSL https://pgp.mongodb.com/server-8.0.asc | sudo gpg -o /usr/share/keyrings/mongodb-server-8.0.gpg --dearmor
echo "deb [ arch=amd64,arm64 signed-by=/usr/share/keyrings/mongodb-server-8.0.gpg ] https://repo.mongodb.org/apt/ubuntu $(lsb_release -cs)/mongodb-org/8.0 multiverse" | sudo tee /etc/apt/sources.list.d/mongodb-org-8.0.list
```

2. Install MongoDB Community Server (includes `mongod` and `mongosh`) and start the service:

```bash
sudo apt-get update
sudo apt-get install -y mongodb-org
sudo systemctl enable --now mongod
```

3. Verify MongoDB is running:

```bash
mongosh --quiet --eval "db.adminCommand({ ping: 1 })"
```

#### Windows

1. Install MongoDB Community Server and MongoDB Shell (`mongosh`) via `winget` in PowerShell (or download the `.msi` installers from the official MongoDB Download Center with **Install MongoDB as a Service** enabled):

```powershell
winget install MongoDB.Server
winget install MongoDB.Shell
```

2. Start the Windows service if it is not already running (Administrator PowerShell):

```powershell
net start MongoDB
```

3. Open a new terminal (so `PATH` refreshes) and verify the connection:

```powershell
mongosh --quiet --eval "db.adminCommand({ ping: 1 })"
```

### Frontend Setup

1. **Go to the frontend directory:**

```bash
cd frontend
```

2. **Install dependencies:**

```bash
npm i
```

What this does:
- Downloads all frontend packages listed in package.json.
- Creates node_modules needed to run/build the frontend.

### Backend Setup (Node.js + Express)

1. **Return to project root (if needed), then enter backend:**

```bash
cd backend
```

2. **Install Node.js dependencies:**

```bash
npm install
```

3. **Configure environment variables:**

Copy `backend/.env.example` to `backend/.env` and update `PORT`, `MONGO_URI`, or `MONGO_DB_NAME` if needed (defaults to `8000`, `mongodb://127.0.0.1:27017`, and `UPI_System`).

4. **Initialize MongoDB schema, validators, indexes, and view:**

```bash
mongosh --file ../database/init_mongodb.js
```

5. **Run the Express backend server:**

```bash
npm run dev
```

Or for production mode:

```bash
npm start
```

6. **Run backend tests:**

```bash
npm test
```

---

## Typical Daily Git Flow

From project root:

```bash
git checkout main
git pull origin main
git checkout feature/<short-description>
git add .
git commit -m "Your clear commit message"
git push origin feature/<short-description>
```

Then update or create your Pull Request on GitHub.

# Transaction History & Privacy API (MongoDB View)

Endpoints:
- `GET /api/transactions/history/?vpa={vpa}` (and legacy `GET /api/transactions/history/{vpa}`)
- `POST /api/transactions/hide`
- `POST /api/transactions/unhide`
- `POST /api/transactions/hidden`

Description:
Retrieves a user's transaction history using a MongoDB read-only view (`vw_user_transaction_history`). Instead of joining accounts in application code, the backend queries the view backed by a `$lookup` aggregation pipeline and filters out transactions stored in the account's `hidden_transaction_ids` array.

Implementation:
- A MongoDB view named `vw_user_transaction_history` joins `transactions` with `accounts` twice to expose `sender_vpa` and `receiver_vpa`.
- Queries filter on indexed `sender_account_id` and `receiver_account_id` fields so MongoDB pushes the filter before `$lookup` and performs an index scan (`IXSCAN`).
- Results are sorted in descending order of `created_at` (latest first).
- Hiding, unhiding, and viewing hidden transactions require bcrypt password verification on the backend.

Response Structure:
- `transaction_id`
- `sender_vpa`
- `receiver_vpa`
- `amount`
- `status`
- `created_at`
- `type`

Transaction Type Logic:
- If `sender_vpa` matches the requested VPA, the transaction type is `DEBIT`.
- If `receiver_vpa` matches the requested VPA, the transaction type is `CREDIT`.
