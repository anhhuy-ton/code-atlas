from pathlib import Path

from app.indexing.walk import MAX_FILE_BYTES, MAX_LINE_CHARS, walk


def test_walk_keeps_source_and_skips_noise(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "main.py").write_text("print('hi')\n")
    (tmp_path / "README.md").write_text("# Hi\n")
    (tmp_path / ".env.example").write_text("KEY=\n")

    (tmp_path / ".git").mkdir()
    (tmp_path / ".git" / "config").write_text("[core]\n")
    (tmp_path / "node_modules" / "pkg").mkdir(parents=True)
    (tmp_path / "node_modules" / "pkg" / "index.js").write_text("x\n")
    (tmp_path / "uv.lock").write_text("lock\n")
    (tmp_path / ".env").write_text("SECRET=1\n")
    (tmp_path / "logo.png").write_bytes(b"\x89PNG\x00\x00")
    (tmp_path / "big.txt").write_text("a" * (MAX_FILE_BYTES + 1))
    (tmp_path / "empty.py").write_text("")
    (tmp_path / "id_rsa").write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    (tmp_path / "server.pem").write_text("-----BEGIN CERTIFICATE-----\n")
    (tmp_path / "app.min.js").write_text("x" * (MAX_LINE_CHARS + 1))

    found = {f.path: f for f in walk(tmp_path)}

    assert sorted(found) == [".env.example", "README.md", "src/main.py"]
    assert found["src/main.py"].language == "python"
    assert len(found["src/main.py"].content_hash) == 64
