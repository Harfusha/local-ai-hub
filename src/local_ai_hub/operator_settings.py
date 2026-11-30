<<<<<<< HEAD:src/local_ai_hub/dashboard_contracts.py
"""Canonical dashboard input choices and small browser presentation contracts."""
=======
"""Canonical local operator runtime override input contract."""
>>>>>>> origin/feat/git-change-intelligence:src/local_ai_hub/operator_settings.py
from __future__ import annotations

from html import escape
from typing import Any

from .agent_identity import AgentScope, MemoryKind


_FEATURES = ("status", "repo", "tasks", "rag", "commands", "coord", "artifacts",
             "code_intelligence", "preprocessing", "subagents", "agent_os", "work_orchestrator")
_BOOLEAN_SETTINGS = frozenset({"preprocessing.enabled",
    "code_intelligence.enabled", "code_intelligence.serena_enabled",
    *(f"features.{name}" for name in _FEATURES)})
_PROFILES = frozenset({"auto", "cpu", "integrated", "low", "balanced", "medium", "high", "max"})
_TELEMETRY_MODES = frozenset({"off", "minimal", "full"})


def operator_settings_patch(requested: Any) -> dict[str, Any]:
    if not isinstance(requested, dict):
        raise ValueError("settings must be an object")
    patch: dict[str, Any] = {}
    for dotted, value in requested.items():
        if not isinstance(dotted, str):
            raise ValueError("setting names must be strings")
        if dotted == "hardware.profile":
            valid = type(value) is str and value in _PROFILES
        elif dotted == "telemetry.mode":
            valid = type(value) is str and value in _TELEMETRY_MODES
        else:
            valid = dotted in _BOOLEAN_SETTINGS and type(value) is bool
        if not valid:
            raise ValueError(f"unsupported or invalid setting: {dotted[:120]}")
        table, name = dotted.split(".", 1)
        patch.setdefault(table, {})[name] = value
    return patch


def memory_scope_options(*, include_all: bool = True, selected: str = "") -> str:
    return ('<option value="">All scopes</option>' if include_all else '') + "".join(
        f'<option value="{escape(scope.value, quote=True)}"{" selected" if scope.value == selected else ""}>{escape(scope.value.title())}</option>'
        for scope in AgentScope
        if include_all or scope is not AgentScope.REPOSITORY
    )


def memory_kind_options(*, include_all: bool = True, selected: str = "") -> str:
    return ('<option value="">All kinds</option>' if include_all else '') + "".join(
        f'<option value="{escape(kind.value, quote=True)}"{" selected" if kind.value == selected else ""}>{escape(kind.value.replace("_", " ").title())}</option>'
        for kind in MemoryKind
    )


RESIDENT_INVENTORY_JS = r"""// BEGIN resident inventory contract
function residentInventoryState(s){
  if(s.snapshot_stale===true||s.loaded_model_inventory_stale===true)return {state:'stale',details:[],names:[]};
  if(s.loaded_models_available===false||s.model_inventory_available===false)return {state:'unknown',details:[],names:[]};
  const hasDetails=Object.prototype.hasOwnProperty.call(s,'loaded_model_details');
  const hasNames=Object.prototype.hasOwnProperty.call(s,'loaded_models');
  const details=hasDetails?s.loaded_model_details:[];
  const names=hasNames?s.loaded_models:[];
  if((hasDetails&&(!Array.isArray(details)||details.some(x=>!x||typeof x.name!=='string'||!x.name)))||
     (hasNames&&(!Array.isArray(names)||names.some(x=>typeof x!=='string'||!x))))return {state:'unknown',details:[],names:[]};
  if(details.length||names.length)return {state:'loaded',details,names:details.length?details.map(x=>x.name):names};
  return {state:hasDetails||hasNames?'none':'unknown',details:[],names:[]};
}
// END resident inventory contract

let residentInventorySnapshot=null,residentInventoryAt=0,residentInventoryInFlight=false,residentRenderSnapshot=null;
function residentInventoryFor(s){
  residentRenderSnapshot=s;
  const current=residentInventoryState(s);
  if(current.state==='loaded'||current.state==='none'){
    residentInventorySnapshot=s;residentInventoryAt=Date.now();return current;
  }
  if(current.state==='unknown'&&residentInventorySnapshot){
    return residentInventoryState({...residentInventorySnapshot,loaded_model_inventory_stale:Date.now()-residentInventoryAt>30000});
  }
  return current;
}
async function loadResidentInventory(){
  if(residentInventoryInFlight||document.visibilityState==='hidden')return;
  residentInventoryInFlight=true;
  const controller=new AbortController(),timer=setTimeout(()=>controller.abort(),5000);
  try{
    const response=await apiFetch('/api/status?scope=process',{cache:'no-store',signal:controller.signal});
    const data=await response.json();
    if(!response.ok||data.success===false)throw new Error('Resident inventory unavailable');
    const inventory=residentInventoryState(data);
    if(inventory.state==='unknown'||inventory.state==='stale')throw new Error('Resident inventory unverified');
    residentInventorySnapshot=data;residentInventoryAt=Date.now();
    if(residentRenderSnapshot)render(residentRenderSnapshot);
  }catch{
    residentInventorySnapshot=null;residentInventoryAt=0;
    if(residentRenderSnapshot)render(residentRenderSnapshot);
  }finally{clearTimeout(timer);residentInventoryInFlight=false;}
}
document.getElementById('residentInventoryRefresh')?.addEventListener('click',()=>loadResidentInventory());
"""


WORKSPACE_INVENTORY_JS = r"""
function workspaceInventoryState(workspace){
  const row=workspace&&typeof workspace==='object'?workspace:{};
  const root=typeof row.root==='string'?row.root:typeof row.repository_root==='string'?row.repository_root:'';
  const availability=typeof row.root_available==='boolean'?(row.root_available?'available':'missing'):root?'unverified':'unknown';
  const raw=row.last_verified_at??row.verified_at;
  const timestamp=typeof raw==='number'&&Number.isFinite(raw)&&raw>0?(raw<1e12?raw*1000:raw):null;
  return {root,availability,verifiedAt:timestamp,
    reason:availability==='missing'?'Root reported missing; ownership and recoverability still require review':
      availability==='available'?'Availability reported by the server':
      root?'Root availability has not been verified':'Root not supplied; root availability has not been verified'};
}
"""
