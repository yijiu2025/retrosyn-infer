"""RDKit 化学工具：结构解析 / 2D 图 / 确定性描述符。"""
from __future__ import annotations

from typing import Any, Dict, List

from rdkit import Chem
from rdkit.Chem import Descriptors, rdMolDescriptors, Draw
from rdkit.Chem import rdDepictor


def canonicalize(smiles: str) -> str:
    """返回规范 SMILES；非法抛 ValueError。"""
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError("无法解析 SMILES")
    return Chem.MolToSmiles(mol, canonical=True)


def parse_structure(text: str) -> Dict[str, Any]:
    """解析 SMILES / MOL / SDF / CDXML 文本为规范 SMILES 与基础性质。"""
    raw = (text or "").strip()
    if not raw:
        return {"ok": False, "error": "内容为空"}
    mol = None
    kind = "smiles"
    try:
        if "<CDXML" in raw or "<cdxml" in raw:
            kind = "cdxml"
            mols = Chem.MolsFromCDXML(raw)
            mol = mols[0] if mols else None
        elif "M  END" in raw:
            kind = "mol"
            mol = Chem.MolFromMolBlock(raw, sanitize=True)
        elif raw.count("$$$$") >= 1:
            kind = "sdf"
            suppl = Chem.SDMolSupplier()
            suppl.SetData(raw, removeHs=False)
            mol = next((m for m in suppl if m is not None), None)
        else:
            mol = Chem.MolFromSmiles(raw)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"解析失败: {exc}", "kind": kind}
    if mol is None:
        return {"ok": False, "error": "这个结构无法被识别为合法分子", "kind": kind}
    try:
        canonical = Chem.MolToSmiles(mol, canonical=True)
        return {
            "ok": True,
            "kind": kind,
            "smiles": canonical,
            "canonical_smiles": canonical,
            "formula": rdMolDescriptors.CalcMolFormula(mol),
            "molecular_weight": round(Descriptors.MolWt(mol), 3),
            "n_atoms": mol.GetNumAtoms(),
        }
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "error": f"解析失败: {exc}", "kind": kind}


def depict(smiles: str, fmt: str = "svg") -> Dict[str, Any]:
    """生成 2D 结构式（SVG / molfile）。"""
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        return {"ok": False, "error": "无法解析 SMILES"}
    rdDepictor.Compute2DCoords(mol)
    if fmt == "molfile":
        return {"ok": True, "format": "molfile", "data": Chem.MolToMolBlock(mol)}
    svg = Draw.MolsToGridImage([mol], molsPerRow=1, subImgSize=(320, 240), useSVG=True)
    return {"ok": True, "format": "svg", "data": str(svg)}


def descriptors(smiles: str) -> Dict[str, Any]:
    """返回确定性 RDKit 描述符（供 LLM 工艺分析引用，不编造数值）。"""
    mol = Chem.MolFromSmiles(smiles)
    if mol is None:
        raise ValueError("无法解析 SMILES")
    canonical = Chem.MolToSmiles(mol, canonical=True)
    return {
        "smiles": canonical,
        "canonical_smiles": canonical,
        "formula": rdMolDescriptors.CalcMolFormula(mol),
        "molecular_weight": round(Descriptors.MolWt(mol), 3),
        "exact_mass": round(Descriptors.ExactMolWt(mol), 4),
        "logp": round(Descriptors.MolLogP(mol), 3),
        "tpsa": round(rdMolDescriptors.CalcTPSA(mol), 3),
        "hbd": rdMolDescriptors.CalcNumHBD(mol),
        "hba": rdMolDescriptors.CalcNumHBA(mol),
        "rotatable_bonds": rdMolDescriptors.CalcNumRotatableBonds(mol),
        "aromatic_rings": rdMolDescriptors.CalcNumAromaticRings(mol),
    }
