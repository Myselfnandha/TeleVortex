# Contributing to TeleVortex

Thank you for contributing to TeleVortex!

## Development Setup

1. Clone the repository and create a `.env` from `.env.example`.
2. **Backend (Python 3.11+)**:
   ```bash
   python3 -m venv venv
   source venv/bin/activate
   pip install -r backend/requirements.txt
   ```
3. **Frontend (Node.js 20+)**:
   ```bash
   cd frontend-reui && npm ci && npm run build
   ```
4. **Rust Core (Rust stable)**:
   ```bash
   cd rust_core && cargo test
   ```

## Running Tests

- **Python**:
  ```bash
  cd backend
  TG_TEST_MODE=1 ../venv/bin/python3 -m pytest -q
  ```
- **Rust**:
  ```bash
  cd rust_core
  cargo fmt --check
  cargo clippy --all-targets -- -D warnings
  cargo test
  ```
- **Frontend**:
  ```bash
  cd frontend-reui
  npm run build
  ```

## Guidelines

- Keep unit tests isolated from production databases, live Telegram sessions, and network calls.
- Never commit `.env`, `.session`, SQLite `.db`, keystores, or personal identifiers.
- Run formatting and tests before opening a pull request.
