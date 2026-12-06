# basic-ai-app

A small AI question-answering app you can build, Dockerize and deploy to AWS. Users ask a question in a Streamlit dashboard. A FastAPI service sends it to an LLM (OpenAI) and stores the question and answer in Postgres. The 20 most recent questions are listed under the input box.

## System design

```
                         AWS Lightsail instance (Ubuntu, Docker Compose)
                ┌───────────────────────────────────────────────────────────┐
Browser ─HTTPS─▶│ Caddy :443 ──app.*──▶ dashboard :8501 (Streamlit)         │
                │   │                        │ HTTP http://api:8000         │
                │   └────────api.*──▶ api :8000 (FastAPI) ──▶ db :5432      │
                │                            │                (Postgres 16) │
                └────────────────────────────┼──────────────────────────────┘
                                             └──HTTPS──▶ OpenAI API
```

| Component | File | Role |
|-----------|------|------|
| **Caddy** | `Caddyfile` | Reverse proxy and the only service with open ports (80/443). Gets and renews HTTPS certificates automatically. Production only. |
| **Dashboard** | `dashboard.py` | Streamlit UI. Calls the API at `API_URL` (`http://api:8000` inside Compose). |
| **API** | `api.py` | FastAPI service. Endpoints: `GET /health`, `POST /ask`, `GET /history`. Interactive docs at `/docs`. |
| **Database** | (`postgres:16` image) | Stores every question and answer in the `questions` table, which the API creates on startup. Data lives in the `pgdata` volume. |
| **LLM** | external | OpenAI Chat Completions, called with **the user's own API key**. The model is set by `OPENAI_MODEL` (default `gpt-4o-mini`). |

Design notes:

- **One image, two services.** The API and the dashboard are built from the same `Dockerfile`. The dashboard overrides the start command.
- **Services find each other by name.** Inside the Compose network, containers reach each other by service name (`db`, `api`), so `DATABASE_URL` uses host `db`, not `localhost`.
- **Only Caddy is exposed in production.** The API, dashboard and database have no published ports. The server firewall allows only 22, 80 and 443.
- **Bring your own key.** Users enter their own OpenAI API key in the dashboard sidebar. The dashboard sends it to the API in an `X-OpenAI-Key` header, and the API uses it for that one request. The key is never stored or logged, and the server has **no** OpenAI key of its own, so nobody can spend the operator's credits. The key travels browser → Caddy over HTTPS, then dashboard → API over the private Docker network.
- **Self-healing.** In production every service has `restart: unless-stopped`, so the stack comes back after a crash or a reboot. It won't come back if you stopped it manually with `docker compose stop`.
- **Bounded logs.** Every production service rotates its container logs (3 × 10 MB) so they can't fill the disk.

### API

| Method | Path | Body | Response |
|--------|------|------|----------|
| GET | `/health` | none | `{"status": "ok"}` |
| POST | `/ask` | `{"question": "..."}` + header `X-OpenAI-Key: sk-...` | `{"answer": "..."}`; 401 if the key is missing or invalid, 429 if its quota is exceeded, 502 for other LLM errors |
| GET | `/history` | none | `[{"question": "...", "answer": "..."}]` (latest 20) |

### Files

```
├── api.py              # FastAPI: talks to the LLM and the database
├── dashboard.py        # Streamlit UI
├── requirements.txt
├── Dockerfile          # shared image for api + dashboard
├── compose.yaml        # local development
├── compose.prod.yaml   # production server (adds Caddy, restart policies, no exposed ports)
├── Caddyfile           # HTTPS hostnames → services
├── .env.example        # config template (copy to .env, never commit .env)
├── .gitignore
├── .dockerignore
├── README.md
└── LICENSE
```

## Database

Postgres runs as a **container on the same server** as the app: the `db` service in `compose.yaml` and `compose.prod.yaml`, using the official `postgres:16` image. It is **not** RDS or a Lightsail managed database.

### How it works

- **First start.** The Postgres image reads `POSTGRES_USER`, `POSTGRES_PASSWORD` and `POSTGRES_DB` from `.env` and creates the user and database. These variables only apply while the `pgdata` volume is empty, so changing them later does nothing to an existing database.
- **Schema.** On startup the API runs `CREATE TABLE IF NOT EXISTS`. No migration tool is used.

  ```sql
  CREATE TABLE questions (
      id         SERIAL PRIMARY KEY,
      question   TEXT,
      answer     TEXT,
      created_at TIMESTAMPTZ DEFAULT now()
  );
  ```

- **Connection.** The API connects with `DATABASE_URL=postgresql://<user>:<password>@db:5432/<db>`. `db` is the Compose service name, resolved on the internal Docker network.
- **Startup order.** A `pg_isready` healthcheck runs every 5 s. The API waits for it with `depends_on: condition: service_healthy`.
- **Access.** No ports are published, and port 5432 is closed in the firewall. Only the other containers on the server can reach the database.

### Where the data lives

Data is stored in the Docker volume `pgdata` on the server's disk.

| Action | Data kept? |
|--------|------------|
| `docker compose restart` / `up -d --build` / `down` | Yes |
| Stopping and starting the Lightsail instance | Yes |
| `docker compose down -v` | **No, the volume is deleted** |
| Deleting the Lightsail instance | **No, unless you have a snapshot or a dump** |

### Inspect it

```bash
docker compose exec db psql -U postgres app        # interactive SQL shell (\dt, \q)
docker compose exec db psql -U postgres app -c "SELECT count(*) FROM questions;"
```

### Backups

Nothing is backed up automatically. Set up both of these:

1. **Lightsail automatic snapshots:** Instance → Snapshots → enable automatic daily snapshots. This backs up the whole disk, including the database.
2. **Nightly `pg_dump`:** run `crontab -e` on the server and add

   ```cron
   0 3 * * * cd ~/basic-ai-app && docker compose -f compose.prod.yaml exec -T db pg_dump --clean --if-exists -U postgres app | gzip > ~/backups/app-$(date +\%F).sql.gz
   ```

   Run `mkdir ~/backups` first, and copy the files **off** the server regularly (for example to S3). To restore one: `gunzip -c ~/backups/app-YYYY-MM-DD.sql.gz | docker compose exec -T db psql -U postgres app`.

### Moving to a managed database

| | Container on Lightsail (current) | Lightsail managed DB / RDS |
|---|---|---|
| Cost | Included in the instance price | About $15/month and up |
| Backups | Manual (above) | Automatic, with point-in-time restore |
| If the server dies | Data goes with it | Data is unaffected |
| Patching and upgrades | You | AWS |

No code changes are needed to switch:

1. Create the managed Postgres database and allow connections from the instance.
   - **Lightsail managed database:** create it in the same region, and the instance can reach it over the private network.
   - **RDS:** first enable **VPC peering** (Lightsail → Account → Advanced) so the instance can reach the default VPC. Then allow port 5432 from the Lightsail CIDR (`172.26.0.0/16`) in the RDS security group. Don't make the RDS instance publicly accessible.
2. `pg_dump` the current data and restore it into the new database with `psql`.
3. Point `DATABASE_URL` in `.env` at the new endpoint.
4. Remove the `db` service, its `depends_on` and the `pgdata` volume from `compose.prod.yaml`, then run `docker compose up -d`.

## Configuration

Copy the template and fill in real values:

```bash
cp .env.example .env
```

| Variable | Example | Notes |
|----------|---------|-------|
| `OPENAI_MODEL` | `gpt-4o-mini` | Any chat model. |
| `POSTGRES_USER` | `postgres` | |
| `POSTGRES_PASSWORD` | *(strong random)* | Use `openssl rand -hex 24` in production. |
| `POSTGRES_DB` | `app` | |
| `DATABASE_URL` | `postgresql://postgres:<password>@db:5432/app` | Must match the three values above. The host is `db`. |
| `API_URL` | `http://api:8000` | How the dashboard reaches the API. |

Use one `KEY=value` per line with no spaces around `=`. Docker Compose strips surrounding quotes, so `KEY="abc"` and `KEY=abc` are the same.

## Run locally

Requires Docker Desktop (or Docker Engine with Compose v2).

```bash
cp .env.example .env        # no OpenAI key needed here: enter yours in the dashboard sidebar
docker compose up --build
```

- Dashboard: http://localhost:8501
- API docs: http://localhost:8000/docs
- Stop: `Ctrl+C`, then `docker compose down`. Add `-v` to also delete the database.

## Deploy to AWS Lightsail

### 0. Prerequisites: AWS account and CLI

If you'll create the server through the Lightsail console, you only need **A**. The AWS CLI commands in step 1 also need **B–D**.

**A. Create and secure an AWS account**

1. Sign up at [aws.amazon.com](https://aws.amazon.com/). You'll need a payment card and phone verification.
2. Turn on **MFA for the root user** (account menu → Security credentials). Don't use the root user for day-to-day work.
3. Create a **budget alert** (Billing and Cost Management → Budgets), for example at $10/month, so a forgotten instance or snapshot doesn't surprise you.

**B. Install the AWS CLI v2**

```bash
brew install awscli          # macOS. Other platforms: see the AWS CLI install guide.
aws --version                # aws-cli/2.x
```

**C. Create a non-root identity for the CLI**

Pick one option.

- **Option 1: IAM Identity Center (recommended).** No long-lived keys are stored on your machine.
  1. IAM Identity Center → Enable. Create a user, and a permission set that uses the Lightsail policy below.
  2. Assign the user and permission set to your account.
  3. On your laptop:
     ```bash
     aws configure sso            # follow the prompts: SSO start URL, region us-east-1, choose the account/role
     aws sso login --profile <profile-name>
     export AWS_PROFILE=<profile-name>
     ```
- **Option 2: IAM user with access keys (simpler).**
  1. IAM → Users → Create user (no console access needed), and attach the Lightsail policy below.
  2. Open the user → Security credentials → Create access key → use case **Command Line Interface**.
  3. On your laptop:
     ```bash
     aws configure
     # AWS Access Key ID:     <key id>
     # AWS Secret Access Key: <secret>
     # Default region name:   us-east-1
     # Default output format: json
     ```

  The keys are saved in `~/.aws/credentials`. Never commit them or paste them into code, rotate them now and then, and delete them when you're done.

**Lightsail-only policy.** AWS has no managed policy that covers just Lightsail, so create this one (IAM → Policies → Create policy → JSON) rather than granting full admin:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    { "Effect": "Allow", "Action": "lightsail:*", "Resource": "*" }
  ]
}
```

**D. Verify**

```bash
aws sts get-caller-identity          # prints your account ID and the identity's ARN
aws configure get region             # us-east-1 (or pass --region on each command)
aws lightsail get-regions --query 'regions[].name' --output text   # confirms Lightsail access
```

### 1. Create the server

In the console: Lightsail → Create instance → Linux/Unix → OS Only → **Ubuntu 24.04 LTS**, **1 GB** plan ($7/month, dual-stack). Then:

- Networking → create a **static IP** and attach it to the instance.
- Firewall: allow **22, 80 and 443** only. Do not open 5432, 8000 or 8501.

Or with the AWS CLI:

```bash
aws lightsail create-key-pair --key-pair-name my-ai-app-key \
  --query privateKeyBase64 --output text > my-ai-app-key.pem && chmod 600 my-ai-app-key.pem
aws lightsail create-instances --instance-names my-ai-app --availability-zone us-east-1a \
  --blueprint-id ubuntu_24_04 --bundle-id micro_3_0 --key-pair-name my-ai-app-key
aws lightsail allocate-static-ip --static-ip-name my-ai-app-ip
aws lightsail attach-static-ip --static-ip-name my-ai-app-ip --instance-name my-ai-app
aws lightsail put-instance-public-ports --instance-name my-ai-app --port-infos \
  fromPort=22,toPort=22,protocol=tcp fromPort=80,toPort=80,protocol=tcp fromPort=443,toPort=443,protocol=tcp
aws lightsail get-static-ip --static-ip-name my-ai-app-ip --query staticIp.ipAddress --output text
```

#### Choosing a plan

| Plan | Price/mo | RAM | Verdict |
|------|----------|-----|---------|
| nano | $5 | 0.5 GB | Too small. The OS plus 4 containers needs about 700 MB. |
| **micro** | **$7** | **1 GB** | **Recommended, with a 2 GB swap file (step 3).** |
| small | $12 | 2 GB | Comfortable headroom. No swap needed. |

- Running, the four containers use about 250 MB in total (55–70 MB each). Memory only spikes during `docker compose up --build`, while pip installs packages, and the swap file absorbs that.
- Skip the cheaper **IPv6-only** plans. GitHub has no IPv6, so `git clone` and `git pull` fail. Docker Hub needs extra setup, and visitors without IPv6 can't open the site.
- You can't shrink an instance later from a snapshot, because a snapshot can't restore onto a smaller disk (60 GB → 40 GB). To downsize, create a new instance, redeploy, copy the database with `pg_dump` (see [Operations](#operations)), then move the static IP across.

### 2. Fork the repo and choose hostnames

The committed `Caddyfile` contains this project's own hostnames, so you need your own copy. **Fork** this repo on GitHub, or create your own repo and push the code to it. Then edit `Caddyfile` in your copy so both hostnames resolve to **your** static IP:

- **Your own domain:** add A records `app` and `api` pointing at the static IP, then use `app.yourdomain.com` and `api.yourdomain.com`.
- **No domain:** use [sslip.io](https://sslip.io). For example, IP `1.2.3.4` becomes `app.1-2-3-4.sslip.io` and `api.1-2-3-4.sslip.io`. These resolve automatically, and Caddy can still get real certificates for them.

Commit and push the change to your copy. Caddy requests certificates as soon as it starts, so the hostnames must already resolve to your server. Otherwise certificate requests fail and are retried.

### 3. Add swap and install Docker on the server

```bash
ssh -i my-ai-app-key.pem ubuntu@<STATIC_IP>

# 2 GB swap file, persisted across reboots (required on the 1 GB plan)
sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
sudo mkswap /swapfile && sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
free -h                   # Swap line should show 2.0Gi

curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu
exit                      # log out and back in for the group change to apply
```

### 4. Deploy

```bash
# on the server (SSH back in after step 3)
git clone https://github.com/<your-username>/basic-ai-app.git   # your fork, with your Caddyfile
cd basic-ai-app
cp .env.example .env && nano .env     # set a strong DB password (in POSTGRES_PASSWORD and DATABASE_URL)
chmod 600 .env
echo 'export COMPOSE_FILE=compose.prod.yaml' >> ~/.bashrc && source ~/.bashrc

docker compose pull && docker compose up -d   # downloads the prebuilt image from GHCR
docker compose ps                     # all four services should be "Up"
docker compose logs -f caddy          # watch for the certificate being issued
```

Open `https://app.<your-host>` and you're done.

### 5. Verify

```bash
curl https://api.<your-host>/health                     # {"status":"ok"}
curl -X POST https://api.<your-host>/ask -H 'content-type: application/json' \
  -H 'X-OpenAI-Key: <your key>' -d '{"question":"hello"}'
```

## Operations

**Ship an update**

```bash
git push        # laptop. GitHub builds the image, pushes it to GHCR and deploys it
```

Watch progress in the repo's **Actions** tab. To deploy by hand instead, run `git pull && docker compose pull && docker compose up -d` on the server.

**Roll back**

```bash
# on the server: redeploy an earlier commit's image
IMAGE_TAG=<old-commit-sha> docker compose up -d
```

**One-time setup for automatic deploys**

1. Make a key used only by GitHub: `ssh-keygen -t ed25519 -N "" -f gh_deploy_key` (laptop).
2. Append `gh_deploy_key.pub` to `~/.ssh/authorized_keys` on the server.
3. Repo Settings → Secrets and variables → Actions, add `SERVER_IP`, `SERVER_USER` (for example `ubuntu`) and `SSH_KEY` (contents of `gh_deploy_key`). Then delete the local key files.
4. In the Lightsail **Networking** tab, allow SSH (port 22) from anywhere. GitHub's runner IPs change, so they can't be allow-listed.
5. Repo Settings → Actions → General → Workflow permissions: **Read and write**.
6. After the first run, make the package public (GitHub profile → Packages → `basic-ai-app` → Package settings), or on the server run `docker login ghcr.io` with a read-only token (`read:packages`).
7. On a fork, the image is `ghcr.io/<your-username>/basic-ai-app`. Set `IMAGE=ghcr.io/<your-username>/basic-ai-app` in the server's `.env`, or edit the default in `compose.prod.yaml`.

Note: `.env` stays on the server, and the image never contains it.

**Back up and restore the database**

```bash
docker compose exec -T db pg_dump --clean --if-exists -U postgres app > backup.sql
docker compose exec -T db psql -U postgres app < backup.sql
```

`--clean --if-exists` makes the dump drop and recreate the table before loading the rows. Without it, restoring into a running database fails with `relation "questions" already exists` and duplicate-key errors, because the API has already created the table, and no rows from the backup are loaded. The commands assume the default `POSTGRES_USER=postgres` and `POSTGRES_DB=app`; adjust `-U` and the database name if you changed them.

Schedule the backup with `crontab -e`, copy backups off the server, and turn on automatic snapshots in Lightsail.

**Useful commands**

| Command | Purpose |
|---------|---------|
| `docker compose ps` | Service status |
| `docker compose logs -f api` | Follow one service's logs |
| `docker compose restart dashboard` | Restart one service |
| `docker compose down` | Stop everything (data is kept) |
| `free -h` | Memory and swap use |
| `docker stats --no-stream` | Memory use per container |

## Troubleshooting

| Symptom | Likely cause | Fix |
|---------|--------------|-----|
| Site doesn't load | Ports 80/443 closed | Open them in the Lightsail firewall |
| Caddy certificate errors | Hostname doesn't resolve to the server yet | Check DNS / the sslip.io hostname, then wait |
| Build killed or frozen | Out of memory | Check `free -h` shows swap (step 3), or move to the 2 GB plan |
| API can't reach the database | `DATABASE_URL` uses `localhost` | Use host `db` |
| "Ask" button greyed out | No key entered | Paste your OpenAI API key in the sidebar |
| "Invalid OpenAI API key." | Wrong or revoked key | Check the key at platform.openai.com/api-keys |
| "rate limit or quota exceeded" | The key's account is out of credit or rate-limited | Add credit or wait, in the OpenAI console |
| Restore shows "already exists" / duplicate key errors | Dump made without `--clean --if-exists` | Re-dump with those flags, or restore into an empty database |
| Change not showing | Old image still running | Check the Actions tab, then `docker compose pull && docker compose up -d` |

## Security checklist

- [ ] Only ports 22, 80 and 443 are open
- [ ] No `ports:` on `db`, `api` or `dashboard` in `compose.prod.yaml`
- [ ] `.env` exists only on the server, with `chmod 600`, and never in git
- [ ] No OpenAI key on the server: users bring their own, so the app can't spend the operator's credits
- [ ] `/history` is public: anyone who opens the dashboard sees the last 20 questions from all users, so don't ask anything sensitive
- [ ] Strong, random database password
- [ ] `sudo apt update && sudo apt upgrade` regularly
- [ ] Backups and Lightsail snapshots enabled

## Tear down

Stopped instances are still billed. To delete everything:

```bash
aws lightsail delete-instance --instance-name my-ai-app
aws lightsail release-static-ip --static-ip-name my-ai-app-ip
aws lightsail delete-key-pair --key-pair-name my-ai-app-key
```

## TODO: GitHub and deployment best practices

Right now the server clones this repo and builds the images itself, and deploys are manual. These steps move to the usual GitHub-based workflow, roughly in priority order.

- [ ] **Move hostnames out of the `Caddyfile`.** Use Caddy environment placeholders (`{$APP_HOST}`, `{$API_HOST}`) set in `.env`, and pass them to the `caddy` service with `env_file: .env`. One repo then works for any server, and forking is no longer needed.
- [ ] **Enable Dependabot.** Turn on version updates for `pip` (`requirements.txt`) and `docker` (base images), plus Dependabot security alerts.
- [ ] **Enable secret-scanning push protection.** Repo Settings → Code security. It blocks pushes that contain API keys.
- [x] **Build images in GitHub Actions and push them to a registry.** Build on each push to `main` and push to GHCR (`ghcr.io/<owner>/basic-ai-app`), tagged with the commit SHA and `latest`. In `compose.prod.yaml`, replace `build: .` with `image:`. The server then only pulls images, so builds no longer need swap, and rolling back means deploying an earlier SHA tag.
- [x] **Deploy automatically from GitHub Actions.** After the build, SSH in to the server and run `docker compose pull && docker compose up -d`. Store the SSH key, host and user as GitHub Secrets. If the workflow ever needs AWS access, use OIDC rather than long-lived access keys.
- [ ] **Add CI checks.** Run lint (for example `ruff`) and tests on every push and pull request, and deploy only when they pass.
- [ ] **Protect the `main` branch.** Require pull requests and passing CI checks before merging.
- [ ] **Pin dependency versions.** Use a lock file or pinned `requirements.txt`, and pin image tags (for example `caddy:2.x.y`) so builds are reproducible. Dependabot keeps the pins up to date.
- [ ] **If the repo becomes private:** the server only needs to pull from GHCR (with a read-only token), or uses a read-only deploy key if it still clones the repo.

## License

See [LICENSE](LICENSE).
