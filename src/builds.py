"""The streamer's PoE2 builds: their character, the guide they follow, and saved snapshots.

Flow ("Ctrl+C de build"): in Path of Building 2, import the character and press
Export > Copy (or copy a guide's PoB code). The clipboard watcher hands the code here;
the bot says what it got, and the streamer says "essa é a minha build" or "essa é a
build alvo". Then "quais passivas eu pego agora?" lists the guide's next passives, in
an order that can be taken. No LLM call for any of this.

Files:
- data/builds/{current,target}.txt and data/builds/saved/*.txt keep the PoB codes.
- The in-game Build Planner folder (Documents/My Games/Path of Exile 2/BuildPlanner)
  gets "DTechBot - Alvo.build" (the guide, next steps marked) and one
  "DTechBot - Minha build <date>.build" per saved character, so going back to an
  older build is picking it in the passive tree's menu (P). Only files named
  "DTechBot - *.build" are ever written or pruned there.
"""
from __future__ import annotations

import asyncio
import json
import logging
import re
import time
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Callable

import aiohttp

from src.knowledge import DEFAULT_DIR
from src.passive_tree import TREE_URL, PassiveTree, passive_points
from src.pob import PobBuild, read_code

log = logging.getLogger(__name__)

BUILDS_DIR = DEFAULT_DIR.parent / "builds"
TREE_PATH = DEFAULT_DIR / "tree.json"
TREE_MAX_AGE_S = 7 * 24 * 3600
PENDING_S = 600.0  # a copied build waits this long for "minha" / "alvo"
NEXT_SHOWN = 8
NEXT_MARKED = 5
MAX_SAVED = 10
PREFIX = "DTechBot - "


def default_planner_dir() -> Path:
    return Path.home() / "Documents" / "My Games" / "Path of Exile 2" / "BuildPlanner"


def _norm(text: str) -> str:
    t = unicodedata.normalize("NFKD", text.casefold())
    t = "".join(c for c in t if not unicodedata.combining(c))
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


_TARGET_RE = re.compile(r"\b(?:alvo|guia|segue essa|seguir essa|vou seguir)\b")
_MINE_RE = re.compile(r"\b(?:minha build|meu personagem|build atual|minha arvore)\b")
_SAVE_RE = re.compile(r"\b(?:salva|salvar|guarda|guardar|registra|atualiza|e essa|essa e)\b")
_PASSIVE_RE = re.compile(r"\b(?:passiva|passivas|talento|talentos|arvore|pontos?)\b")
# "quais passivas eu pego?" yes; "qual a melhor passiva pra minion?" goes to the coach.
_NEXT_RE = re.compile(r"\b(?:proxim\w*|pego|pegar|coloc\w*|boto|botar|ponho|falta\w*)\b")
_BACK_RE = re.compile(r"\b(?:volta|voltar|antiga|anterior|salvas|salvei)\b")


def build_intent(text: str) -> str | None:
    """'target' | 'mine' | 'next' | 'back' | None, from what the streamer said."""
    t = _norm(text)
    if "build" in t or "arvore" in t or "personagem" in t:
        if _TARGET_RE.search(t) and not _NEXT_RE.search(t):
            return "target"
        if _BACK_RE.search(t) and "build" in t:
            return "back"
        if _MINE_RE.search(t) and _SAVE_RE.search(t):
            return "mine"
    if _PASSIVE_RE.search(t) and _NEXT_RE.search(t):
        return "next"
    return None


class BuildBook:
    def __init__(
        self,
        *,
        data_dir: Path = BUILDS_DIR,
        planner_dir: Path | None = None,
        tree_path: Path = TREE_PATH,
        clock: Callable[[], float] = time.time,
        user_agent: str = "DTechBot/0.1 (personal PoE2 build helper)",
    ) -> None:
        self._dir = data_dir
        self._planner = planner_dir if planner_dir is not None else default_planner_dir()
        self._tree_path = tree_path
        self._clock = clock
        self._ua = user_agent
        self.tree: PassiveTree | None = None
        self.current: PobBuild | None = None
        self.target: PobBuild | None = None
        self._pending: tuple[float, str, PobBuild] | None = None
        self._lock = asyncio.Lock()

    # ----- startup -------------------------------------------------------------------
    async def load(self) -> None:
        """Saved builds from disk; the tree is fetched on first use."""
        for name in ("current", "target"):
            try:
                code = (self._dir / f"{name}.txt").read_text(encoding="utf-8")
            except OSError:
                continue
            build = read_code(code)
            if build is not None:
                setattr(self, name, build)
        if self.current or self.target:
            log.info(
                "PoE2 builds: mine %s, target %s",
                self.current.short() if self.current else "-",
                self.target.short() if self.target else "-",
            )

    async def ensure_tree(self) -> PassiveTree | None:
        async with self._lock:
            if self.tree is not None:
                return self.tree
            fresh = False
            try:
                fresh = self._clock() - self._tree_path.stat().st_mtime < TREE_MAX_AGE_S
            except OSError:
                pass
            if not fresh:
                await self._download_tree()
            self.tree = await asyncio.to_thread(PassiveTree.load, self._tree_path)
            if self.tree is None:
                log.warning("passive tree data unavailable (%s)", TREE_URL)
            return self.tree

    async def _download_tree(self) -> None:
        try:
            timeout = aiohttp.ClientTimeout(total=60)
            async with aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": self._ua}) as s:
                async with s.get(TREE_URL) as resp:
                    if resp.status != 200:
                        log.info("passive tree download -> HTTP %s", resp.status)
                        return
                    body = await resp.read()
            json.loads(body)  # keep the old copy if this one is broken
            self._tree_path.parent.mkdir(parents=True, exist_ok=True)
            self._tree_path.write_bytes(body)
            log.info("passive tree downloaded (%d KB)", len(body) // 1024)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, OSError) as exc:
            log.info("passive tree download failed: %s", type(exc).__name__)

    # ----- clipboard -------------------------------------------------------------------
    def copied(self, code: str) -> str | None:
        """A PoB code was copied: keep it until the streamer says whose it is."""
        build = read_code(code)
        if build is None or build.tree is None:
            return None
        self._pending = (self._clock(), code, build)
        log.info("build copied: %s", build.short())
        return (
            f"🧩 Build copiada: {build.short()}. Fala \"essa é a minha build\" "
            "ou \"essa é a build alvo\"."
        )

    def _take_pending(self) -> tuple[str, PobBuild] | None:
        if self._pending is None or self._clock() - self._pending[0] > PENDING_S:
            return None
        _, code, build = self._pending
        self._pending = None
        return code, build

    # ----- commands --------------------------------------------------------------------
    async def command(self, text: str) -> str | None:
        """Answer a build request from the streamer, or None if it isn't one."""
        intent = build_intent(text)
        if intent is None:
            return None
        try:
            if intent == "target":
                return await self._set("target")
            if intent == "mine":
                return await self._set("current")
            if intent == "back":
                return self._saved_list()
            return await self.next_passives()
        except Exception:  # never let a build command take the chat loop down
            log.exception("build command failed")
            return "Deu ruim lendo as builds agora. Tenta copiar o código de novo."

    async def _set(self, which: str) -> str:
        pending = self._take_pending()
        if pending is None:
            return "Copia o código no Path of Building 2 primeiro (Export → Copy) e me fala de novo."
        code, build = pending
        setattr(self, which, build)
        self._save_code(f"{which}.txt", code)
        tree = await self.ensure_tree()
        if which == "current":
            stamp = datetime.now().strftime("%d-%m %Hh%M")
            self._save_code(f"saved/{stamp}.txt", code)
            if tree is not None:
                self._write_build(f"{PREFIX}Minha build {stamp}", build, build.tree.nodes, tree)
                self._prune_saved()
            msg = f"Salvei sua build: {build.short()}."
            if tree is not None:
                msg += f' No jogo ela aparece como "{PREFIX}Minha build {stamp}" no menu da árvore (P).'
        else:
            msg = f"Build alvo: {build.short()}."
        if self.target is not None and tree is not None:
            self._write_target(tree)
            if self.current is not None:
                msg += " " + self._next_text(tree)
            else:
                msg += " Agora copia a SUA build no PoB e fala \"essa é a minha build\"."
        return msg

    async def next_passives(self) -> str:
        if self.target is None:
            return "Ainda não tenho a build alvo: copia o código do guia no PoB e fala \"essa é a build alvo\"."
        if self.current is None:
            return "Falta a sua build: importa o personagem no PoB, copia (Export → Copy) e fala \"essa é a minha build\"."
        tree = await self.ensure_tree()
        if tree is None:
            return "Não consegui baixar a árvore de passivas agora. Tenta de novo daqui a pouco."
        return self._next_text(tree)

    # ----- the plan ------------------------------------------------------------------------
    def _goal(self):
        level = self.current.level if self.current else 1
        return self.target.spec_for_level(level) if self.target else None

    def _next_text(self, tree: PassiveTree) -> str:
        goal = self._goal()
        if goal is None or self.current is None or self.current.tree is None:
            return ""
        plan = tree.plan(self.current.tree.nodes, goal.nodes)
        stage = f" ({goal.title})" if goal.title and len(self.target.specs) > 1 else ""
        if not plan.add:
            text = f"Você já tem todas as passivas da build alvo{stage}!"
        else:
            text = f"Faltam {len(plan.add)} passivas da build alvo{stage}. Próximas: {tree.describe(plan.add, NEXT_SHOWN)}."
        spec = self.current.tree
        free = (
            passive_points(self.current.level) + tree.granted_points(spec.nodes)
            - tree.main_points_used(spec.nodes, spec.weapon_set)
        )
        if free > 0 and plan.add:
            text += f" Você deve ter uns {free} pontos livres."
        if plan.refund:
            text += f" {len(plan.refund)} passivas suas não estão no guia (dá pra devolver com gold)."
        return text

    def context(self) -> str | None:
        """Build summary for the coach's <dados_poe2> block."""
        if self.current is None and self.target is None:
            return None
        lines = []
        for label, b in (("Build do streamer", self.current), ("Build alvo (guia)", self.target)):
            if b is None:
                continue
            skills = "; ".join(
                f"{g.main} + " + ", ".join(n for n, _, sup in g.gems if sup)
                for g in b.skills[:6]
            ).replace(" + ;", ";")
            lines.append(f"{label}: {b.short()}. Gemas: {skills or '?'}")
        if self.tree is not None and self.current is not None and self.target is not None:
            lines.append("Plano da árvore: " + self._next_text(self.tree))
        return "\n".join(lines)

    # ----- files -----------------------------------------------------------------------------
    def _save_code(self, name: str, code: str) -> None:
        path = self._dir / name
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(code.strip(), encoding="utf-8")
        except OSError as exc:
            log.warning("could not save build %s: %s", name, exc)

    def _write_target(self, tree: PassiveTree) -> None:
        goal = self._goal()
        if goal is None:
            return
        nxt: list[int] = []
        if self.current is not None and self.current.tree is not None:
            nxt = tree.plan(self.current.tree.nodes, goal.nodes).add[:NEXT_MARKED]
        notes = {n: f"<green>{{DTechBot: próximo passo {i}}}" for i, n in enumerate(nxt, 1)}
        stages = self._stages()
        self._write_build(f"{PREFIX}Alvo", self.target, goal.nodes | set(stages), tree, notes, stages)

    def _stages(self) -> dict[int, tuple[int, int]]:
        """node -> (from level, to level), when the guide has one tree per level range.

        Tree i covers levels from the previous tree's level up to its own (the last one
        up to 100); a passive spans every range whose tree has it."""
        t = self.target
        if t is None or len(t.specs) < 2 or not all(s.level is not None for s in t.specs):
            return {}
        ordered = sorted(t.specs, key=lambda s: s.level or 0)
        spans: dict[int, tuple[int, int]] = {}
        prev = 0
        for i, spec in enumerate(ordered):
            end = 100 if i == len(ordered) - 1 else (spec.level or 100)
            for n in spec.nodes:
                lo, hi = spans.get(n, (prev, end))
                spans[n] = (min(lo, prev), max(hi, end))
            prev = spec.level or prev
        return spans

    def _write_build(
        self,
        name: str,
        build: PobBuild,
        nodes: set[int],
        tree: PassiveTree,
        notes: dict[int, str] | None = None,
        stages: dict[int, tuple[int, int]] | None = None,
    ) -> None:
        notes, stages = notes or {}, stages or {}
        passives: list[object] = []
        for skill in sorted(nodes):
            node = tree.nodes.get(skill)
            if node is None or node.start:
                continue
            entry: dict[str, object] = {"id": node.id}
            if skill in notes:
                entry["additional_text"] = notes[skill]
            if skill in stages and stages[skill] != (0, 100):
                entry["level_interval"] = list(stages[skill])
            passives.append(entry if len(entry) > 1 else node.id)
        skills = []
        for group in build.skills:
            actives = [gid for _, gid, sup in group.gems if not sup and gid.startswith("Metadata/") and "Meta" not in gid.rsplit("/", 1)[-1]]
            if not actives:
                continue
            supports = [gid for _, gid, sup in group.gems if sup and gid.startswith("Metadata/")]
            skill: dict[str, object] = {"id": actives[0]}
            if supports:
                skill["support_skills"] = supports
            skills.append(skill)
        body: dict[str, object] = {
            "name": name,
            "author": "DTechBot",
            "description": f"{build.short()} — gerado pelo DTechBot a partir do Path of Building 2.",
            "passives": passives,
        }
        asc = tree.ascendancy_id(build.ascendancy)
        if asc:
            body["ascendancy"] = asc
        if skills:
            body["skills"] = skills
        path = self._planner / f"{_safe(name)}.build"
        try:
            if not self._planner.parent.exists():
                log.info("PoE2 Build Planner folder not found (%s): .build not written", self._planner)
                return
            self._planner.mkdir(exist_ok=True)
            path.write_text(json.dumps(body, ensure_ascii=False, indent=1), encoding="utf-8")
            log.info("wrote %s (%d passives)", path.name, len(passives))
        except OSError as exc:
            log.warning("could not write %s: %s", path.name, exc)

    def _prune_saved(self) -> None:
        """Keep only the newest MAX_SAVED "Minha build" files (ours only)."""
        try:
            mine = sorted(
                self._planner.glob(f"{PREFIX}Minha build *.build"),
                key=lambda p: p.stat().st_mtime, reverse=True,
            )
            for old in mine[MAX_SAVED:]:
                old.unlink()
        except OSError:
            pass

    def _saved_list(self) -> str:
        try:
            mine = sorted(
                self._planner.glob(f"{PREFIX}Minha build *.build"),
                key=lambda p: p.stat().st_mtime, reverse=True,
            )
        except OSError:
            mine = []
        if not mine:
            return "Ainda não salvei nenhuma build sua. Copia ela no PoB e fala \"essa é a minha build\"."
        names = ", ".join(p.stem.removeprefix(PREFIX) for p in mine[:3])
        return (
            f"Suas builds salvas: {names}. No jogo, aperta P e escolhe uma no menu do Build "
            "Planner pra ver o que realocar."
        )


def _safe(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*]+', "", name).strip()
