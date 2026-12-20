# Andaaz Se

Turn a cooking video into an editable recipe. When the cook says “thoda sa”, replay the gesture, pin the useful moment and write what a first-time cook should see.

[Open the live demo](https://54.90.134.13/) · [Try Dadi’s gajar ka halwa](https://54.90.134.13/#example) · [Deploy to EC2](#deploy-to-ec2)

The demo accepts **MP4, MOV and WebM videos up to 15 minutes and 2 GiB**. You can try the sample without uploading a family recording.

## How we use AWS

The public demo runs on **Amazon EC2** in N. Virginia (`us-east-1`). We use `ENGINE=cpu` so the EC2 instance handles transcription and recipe generation with faster-whisper and the Python recipe engine. We tested the full upload-to-recipe flow with the [synthetic speech clip](tests/fixtures/speech.mp4).

| Service | Role in the deployment |
| --- | --- |
| Amazon EC2 | An Ubuntu `m7i-flex.large` instance runs Nginx and Docker. FastAPI serves the exported Next.js site and processes one video at a time in a background worker. |
| Amazon EBS | A 50 GiB gp3 disk backs the Docker volumes. `andaaz-recipes` holds the SQLite database, processed clips and frames. `andaaz-whisper` caches the speech model. |
| Amazon VPC security groups | HTTP and HTTPS reach Nginx on ports 80 and 443. SSH is restricted to the administrator’s IP. The application listens on the host’s loopback interface at `127.0.0.1:8000`. |
| AWS IAM | An EC2 instance role supplies temporary credentials to Boto3 when the AWS processing engine is enabled. |

### Optional AWS processing

We also built an [AWS adapter](backend/aws.py) for matching speech to what the cook does on screen. **Bedrock access is still pending**, so this path has yet to pass an end-to-end test. Selecting the CPU engine was a deployment choice. A failed AWS job does not retry on the CPU.

1. FFmpeg extracts mono audio. The backend uses **Boto3** to put the WAV file in a private **Amazon S3** bucket under `andaaz/`. The full video stays on EC2.
2. **Amazon Transcribe** returns word timestamps for Hindi (`hi-IN`) or Indian English (`en-IN`). The worker reads the transcript from S3 and groups the words into numbered segments.
3. A **Strands Agents** Python agent sends those segments and up to 16 timestamped frames to a multimodal model on **Amazon Bedrock**. We configured Amazon Nova Pro. The agent asks for recipe steps, supporting speech IDs and visual cues.
4. The [frame matcher](ml/src/align.py) ranks the candidate moments for each step. The cook can replay and correct the match before saving.

The worker attempts to delete the Transcribe job, audio and transcript after processing. A bucket lifecycle rule covers files left by interrupted jobs. Supplying your own timestamped transcript skips these AWS calls.

## Start on Windows

1. Extract the packaged app to a writable folder. For a Git clone or GitHub source ZIP, follow the [frontend build steps](#development) first.
2. Install 64-bit Python 3.12 or use your existing Python 3.11 or 3.13 installation.
3. Double-click **Start-Windows.bat**. On the first run it creates a local virtual environment, installs the Python packages and opens [the app](http://127.0.0.1:8000). Keep the terminal open. Press Ctrl+C to finish.

The packaged app includes a built Next.js frontend. You only need Node.js to change or rebuild it. Run from the extracted folder. If using PowerShell, the equivalent command is `py -3.13 launch.py` for Python 3.13. On macOS or Linux run `python3 launch.py`. Port 8000 must be free.

### Prepare for the demo

Run `python launch.py --prepare` once online using the same user account as the demo. This installs dependencies, downloads the default multilingual Whisper base model (about 148 MB) and transcribes the included English test clip. The test pattern and synthetic voice exercise the pipeline. They do not demonstrate visual cooking accuracy. Set `HF_HUB_OFFLINE=1` in .env after the download for offline use.

- Choose **Sample recipe** to explore the handwritten halwa example. It uses an illustrative photo and authored steps.
- Choose **Upload video** or **Record** for an actual draft. The server normalizes the video to H.264/AAC MP4. A browser that cannot play the original format may still play the processed clip.
- Pick Hindi, English or automatic detection. Give the dish a name. CPU mode translates speech into English and groups it into draft instructions. Recipe names default to “Family recipe” on CPU.
- Use **½× speed** and **Compare before & after**. Click a thumbnail or scrub the video and click **Pin**. A suggested moment can be wrong, especially with a moving camera.
- Check measurements, revise the instructions and add missing cues. Mark reviewed steps, then save. **Cook mode** shows one step at a time. Read-aloud uses the voices available in the browser.
- If speech is unclear, upload again and select **Use my own timestamped transcript**. Add one line per step. This mode skips model downloads and external inference.

```text
00:00 Warm a little ghee in the pan.
00:05 Add the grated carrots and stir until the strands soften.
00:14 Pour in the milk.
```

**Privacy and storage.** Ask permission before filming or uploading. The live demo processes recordings on EC2. A random HTTP-only cookie identifies your cookbook. Clearing cookies or switching browsers or hosts gives you a different cookbook. The app keeps drafts, frames and processed recordings for 30 days from the last save by default, under `var/` locally or `/data` in Docker. Cleanup runs hourly. Delete a recipe sooner from **My cookbook**. Export JSON for recipe data and transcript, or print to PDF for a permanent cooking copy. Neither export embeds the entire recording.

## What runs where

| Mode | Speech and frames | What to check |
| --- | --- | --- |
| CPU, default | Faster Whisper, phrase splitting, common ingredient names, explicit amounts and cue words. Samples local motion near vague language. | Motion can be a camera move. The CPU path does not identify objects, infer spoon sizes or translate a gesture into grams. |
| Manual transcript | User-provided timestamps, original frames and local motion analysis. | Text remains in the supplied language. Each line becomes a step. |
| GPU, optional | The original ml/inference.py CLI invokes Whisper, Qwen vision and text, grounding, and optional yellow-label OCR. | Requires a dedicated CUDA environment. Weak captions and unit conflicts need review. |
| AWS, optional | S3, Amazon Transcribe, a Strands agent using a multimodal Bedrock model, then the original frame matcher. | Cloud charges apply. Only enable after configuring access controls, retention and consent. |

All modes save the draft separately from the supporting evidence. GPU and AWS adapters call the supplied ml/src/align.py matcher on frame captions with its existing weights. A candidate is a suggestion. An unmatched frame stays marked for review. The archived benchmark in ml/results/RESULTS.md measures caption ranking on its particular test set. It provides no end-to-end accuracy estimate for this app.

## Development

Use Python 3.12 and Node 24 for parity with the build. The application runs as a single FastAPI process with a background worker and durable SQLite queue. Client routes use URL fragments, so the built interface works without a separate Node server.

```sh
python -m venv .venv
# On Windows use .venv\Scripts\activate.bat in Command Prompt
# On POSIX shells use source .venv/bin/activate
python -m pip install -r requirements-dev.txt
cd frontend
npm ci
npm run build
npm run check
cd ..
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
```

For hot reload leave FastAPI running and run `npm run dev` inside frontend in another terminal. Use [the Next.js dev server](http://127.0.0.1:3000). It forwards /api to port 8000. Run `npm run build` again to refresh frontend/out. A fresh Git clone requires this build because generated outputs are ignored. The distribution ZIP already has it.

### Docker

Run `docker compose up --build` from the project root to build the CPU app. Open [the local app](http://127.0.0.1:8000). The named recipes and speech volumes retain data and downloaded models when the container restarts. Use `docker compose down` to stop it. The supplied Compose file is for a local CPU deployment.

### Project map

| Location | Purpose |
| --- | --- |
| frontend/app, components, lib | Next.js App Router, React with TypeScript, camera, recipe reviewer and cookbook |
| backend/main.py, store.py, worker.py | HTTP routes, browser-scoped storage, queue, retention and error handling |
| backend/media.py, engines.py, recipe.py, aws.py | Video normalization, CPU and GPU adapters, evidence checks and cloud integration |
| tests/, scripts/, .github/workflows/ | Automated tests, browser flow, model preparation and CI |
| docs/ | Deployment, API, verification and demo notes |

See [the demo plan](docs/DEMO.md), [deployment and API notes](docs/OPERATIONS.md) and [test report](docs/VERIFICATION.md). The original Git database, personal recordings, virtual environments, node_modules and cloud credentials are excluded. To work in the original Git clone, copy the added files into the checkout and keep its existing .git and ml directories.

### Credits

The original model and notebooks are supplied by the project team. See ml/data/DATA.md for provenance. The opening kitchen photograph was generated for this interface. The halwa walkthrough is illustrative. Local DM Sans, Fraunces and Caveat fonts have their OFL notices under frontend/public/assets. Icons use lucide-react. Check the original sample imagery, datasets and model licenses before making the repository public. The server never publishes the archived results directory.
