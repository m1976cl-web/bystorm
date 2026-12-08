# /// script
# requires-python = ">=3.11"
# dependencies = [
#     "fastapi",
#     "uvicorn",
# ]
# ///

import os
import re
import math
import json
import uuid
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime
from fastapi import FastAPI, HTTPException, Query, Path
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from typing import Optional, Dict, List

app = FastAPI(
    title="Tormenta Indumentaria Workshop Optimizer",
    description="Herramienta de escalado de patrones y cálculo de materiales para slow fashion. Release v2.1: pedidos punta a punta.",
    version="2.1.0"
)

# Persistencia JSON. Default: directorio del módulo (comportamiento histórico).
# Los tests redirigen con BYSTORM_DATA_DIR a un tmp_path para no tocar los JSON del repo.
DATA_DIR_ENV = "BYSTORM_DATA_DIR"
DATA_FILENAMES = (
    "products_data.json",
    "clients_data.json",
    "transactions_data.json",
    "production_data.json",
    "inventory_data.json",
    "inventory_movements_data.json",
    "suppliers_data.json",
    "orders_data.json",
)


def _data_dir() -> str:
    configured = os.environ.get(DATA_DIR_ENV, "").strip()
    if configured:
        os.makedirs(configured, exist_ok=True)
        return configured
    return os.path.dirname(os.path.abspath(__file__))


def _data_file(filename: str) -> str:
    return os.path.join(_data_dir(), filename)


_DATA_FILE_ALIASES = {
    "PRODUCTS_FILE": "products_data.json",
    "CLIENTS_FILE": "clients_data.json",
    "TRANSACTIONS_FILE": "transactions_data.json",
    "PRODUCTION_FILE": "production_data.json",
    "INVENTORY_FILE": "inventory_data.json",
    "INVENTORY_MOVEMENTS_FILE": "inventory_movements_data.json",
    "SUPPLIERS_FILE": "suppliers_data.json",
    "ORDERS_FILE": "orders_data.json",
}


def __getattr__(name: str):
    """Lazy aliases so `from main import ORDERS_FILE` sees the current data dir."""
    filename = _DATA_FILE_ALIASES.get(name)
    if filename:
        return _data_file(filename)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# Servir archivos estáticos del frontend
static_dir = os.path.join(os.path.dirname(__file__), "static")
if not os.path.exists(static_dir):
    os.makedirs(static_dir)

# --- MODELOS DE DATOS ---

class PatternScaleRequest(BaseModel):
    bust: float = Field(..., description="Contorno de Busto (cm)", ge=10)
    underbust: float = Field(..., description="Contorno de Bajo Busto (cm)", ge=10)
    waist: float = Field(..., description="Contorno de Cintura (cm)", ge=10)
    neck: float = Field(..., description="Contorno de Cuello (cm)", ge=10)
    base_size: str = Field("M", description="Talla del Molde Base (S, M, L, XL)")
    contour_increment: float = Field(4.0, description="Incremento de contornos por talla (cm)")
    neck_increment: float = Field(1.5, description="Incremento de cuello por talla (cm)")
    scaling_factor: float = Field(1.0, description="Factor de proporcionalidad (multiplicador)")

class BOMItem(BaseModel):
    cinta: float = 0.0  # metros de cinta/cuerina lineal
    argollas: int = 0
    hebillas: int = 0
    remaches: int = 0
    ojalillos: int = 0
    varillas: int = 0
    cadenas: float = 0.0  # metros de cadena lineal
    tachas: int = 0
    mosquetones: int = 0
    # Para moldería de piezas cortadas (máscaras/corsetería)
    panels_count: int = 0
    panel_width: float = 0.0  # cm
    panel_height: float = 0.0  # cm

class MaterialOptimizeRequest(BaseModel):
    roll_width: float = Field(..., description="Ancho del rollo (cm)", ge=1)
    roll_length: float = Field(..., description="Largo del rollo (m)", ge=0.1)
    argollas: int = Field(0, ge=0)
    hebillas: int = Field(0, ge=0)
    remaches: int = Field(0, ge=0)
    ojalillos: int = Field(0, ge=0)
    varillas: int = Field(0, ge=0)
    cadenas: float = Field(0.0, ge=0.0)
    tachas: int = Field(0, ge=0)
    mosquetones: int = Field(0, ge=0)
    product_key: str = Field(..., description="Clave del producto (arnes, mascara, corset, custom)")
    custom_bom: Optional[BOMItem] = None

class PricingConfig(BaseModel):
    """Costos unitarios de insumos del taller. Ajusta estos valores según tu proveedor."""
    cost_cuerina_per_m: float = Field(3500.0, description="Precio por metro lineal de cuerina/cuero")
    cost_cinta_per_m: float = Field(800.0, description="Precio por metro de cinta/correa")
    cost_argolla: float = Field(350.0, description="Precio unitario de argolla metálica")
    cost_hebilla: float = Field(450.0, description="Precio unitario de hebilla reguladora")
    cost_remache: float = Field(50.0, description="Precio unitario de remache")
    cost_ojalillo: float = Field(80.0, description="Precio unitario de ojalillo metálico")
    cost_varilla: float = Field(200.0, description="Precio unitario de varilla de soporte")
    cost_cadena_per_m: float = Field(1200.0, description="Precio por metro de cadena metálica")
    cost_tacha: float = Field(60.0, description="Precio unitario de tacha")
    cost_mosqueton: float = Field(500.0, description="Precio unitario de mosquetón")
    cost_panel_per_m2: float = Field(5000.0, description="Precio por m² de cuero/cuerina para paneles")
    labor_hours: float = Field(3.0, description="Horas de mano de obra por prenda")
    labor_rate_per_hour: float = Field(2000.0, description="Tarifa por hora de mano de obra")
    profit_margin_percent: float = Field(60.0, description="Margen de ganancia (%)")

class QuoteRequest(BaseModel):
    product_key: str = Field(..., description="Clave del producto (arnes, mascara, corset)")
    variant_id: Optional[str] = Field(None, description="ID opcional de la variante de producto")
    pricing: PricingConfig = Field(default_factory=PricingConfig)
    custom_bom: Optional[BOMItem] = None

class ClientCreate(BaseModel):
    name: str = Field(..., min_length=1, description="Nombre del cliente")
    contact: str = Field("", description="Teléfono, email o Instagram")
    notes: str = Field("", description="Notas del taller")
    internal_notes: str = Field("", description="Notas privadas de preferencia del taller")
    preferred_hardware: str = Field("", description="Herraje preferido (plata, dorado, negro)")
    vip_badge: bool = Field(False, description="Insignia de clienta VIP / recurrente")
    preferred_size: str = Field("M")
    gender: str = Field("Unisex", description="Género / Identidad de talle")
    pin: Optional[str] = Field(None, description="PIN de acceso al perfil")
    measurements: Optional[dict] = None
    
    # 22 Medidas Corporales (cm) - Gráfico de Referencia EuroCatLatex / Tormenta
    forehead: float = Field(0.0, ge=0)
    neck: float = Field(0.0, ge=0)
    shoulder_blade: float = Field(0.0, ge=0)
    chest: float = Field(0.0, ge=0)
    bust: float = Field(0.0, ge=0)
    underbust: float = Field(0.0, ge=0)
    waist: float = Field(0.0, ge=0)
    hips: float = Field(0.0, ge=0)
    thigh: float = Field(0.0, ge=0)
    knee: float = Field(0.0, ge=0)
    calf: float = Field(0.0, ge=0)
    ankle: float = Field(0.0, ge=0)
    shoe_size: float = Field(0.0, ge=0)
    sole_length: float = Field(0.0, ge=0)
    crotch_ankle: float = Field(0.0, ge=0)
    bicep: float = Field(0.0, ge=0)
    elbow: float = Field(0.0, ge=0)
    forearm: float = Field(0.0, ge=0)
    wrist: float = Field(0.0, ge=0)
    palm: float = Field(0.0, ge=0)
    u_seam: float = Field(0.0, ge=0)
    arm_length: float = Field(0.0, ge=0)
    height: float = Field(0.0, ge=0)

class ClientResponse(ClientCreate):
    id: str
    created_at: str
    updated_at: str

class TransactionCreate(BaseModel):
    order_id: Optional[str] = None
    client_name: Optional[str] = ""
    type: str = Field("ingreso", description="ingreso o egreso")
    category: str = Field("seña", description="seña, saldo, compra_insumos, gasto_fijo, otro")
    amount: float = Field(..., gt=0)
    payment_method: str = "transferencia"
    date: Optional[str] = None
    notes: Optional[str] = ""

class Transaction(TransactionCreate):
    id: str

class BatchItem(BaseModel):
    product_key: str
    quantity: int
    custom_bom: Optional[BOMItem] = None

class BatchProductionRequest(BaseModel):
    items: List[BatchItem]
    argollas: int = Field(0, ge=0)
    hebillas: int = Field(0, ge=0)
    remaches: int = Field(0, ge=0)
    ojalillos: int = Field(0, ge=0)
    varillas: int = Field(0, ge=0)
    cadenas: float = Field(0.0, ge=0.0)
    tachas: int = Field(0, ge=0)
    mosquetones: int = Field(0, ge=0)
    roll_width: float = Field(140.0, ge=1.0)
    roll_length: float = Field(5.0, ge=0.1)

class StripOptimizeRequest(BaseModel):
    roll_width: float = Field(..., description="Ancho del rollo (cm)", ge=1)
    roll_length: float = Field(..., description="Largo del rollo (m)", ge=0.1)
    strip_width: float = Field(..., description="Ancho de la tira (cm)", ge=0.1)
    strip_length: float = Field(..., description="Largo de la tira (cm)", ge=1)
    strips_needed: int = Field(..., description="Cantidad de tiras necesarias", ge=1)

class ProductionRecord(BaseModel):
    product_name: str
    quantity: int
    materials_cost: float
    labor_cost: float
    retail_price: float
    profit: float
    product_key: Optional[str] = None
    order_id: Optional[str] = None  # link opcional al pedido (v2.1)


class ProductionResponse(ProductionRecord):
    id: str
    date: str

# --- CONSTANTES / BOM CONFIG (Tormenta Indumentaria — vegan slow fashion) ---
# Ver docs/MARCA_TORMENTA.md. Campos extra en products_data.json: category, description, material, vegan, core.

PRODUCT_META_KEYS = {
    "name", "category", "description", "material", "vegan",
    "made_to_order", "core", "tags",
}

BOM_FIELD_KEYS = set(BOMItem.model_fields.keys())

DEFAULT_BOMS = {
    "arnes": BOMItem(
        cinta=2.5, argollas=6, hebillas=4, remaches=12, ojalillos=0, varillas=0, cadenas=0.0, tachas=8, mosquetones=2
    ),
    "arnes_body": BOMItem(
        cinta=5.5, argollas=12, hebillas=8, remaches=24, ojalillos=0, varillas=0, cadenas=1.0, tachas=16, mosquetones=4
    ),
    "arnes_muslo": BOMItem(
        cinta=1.8, argollas=4, hebillas=2, remaches=8, ojalillos=0, varillas=0, cadenas=0.0, tachas=4, mosquetones=2
    ),
    "arnes_cabeza": BOMItem(
        cinta=1.2, argollas=2, hebillas=2, remaches=10, ojalillos=0, varillas=0, cadenas=0.3, tachas=6, mosquetones=0
    ),
    "choker_dring": BOMItem(
        cinta=0.4, argollas=1, hebillas=1, remaches=4, ojalillos=0, varillas=0, cadenas=0.0, tachas=6, mosquetones=0
    ),
    "collar_cadena": BOMItem(
        cinta=0.5, argollas=3, hebillas=1, remaches=6, ojalillos=0, varillas=0, cadenas=0.6, tachas=4, mosquetones=1
    ),
    "corset_underbust": BOMItem(
        cinta=3.5, argollas=0, hebillas=0, remaches=8, ojalillos=16, varillas=12, panels_count=4, panel_width=25.0, panel_height=35.0, cadenas=0.0, tachas=6, mosquetones=0
    ),
    "corset_overbust": BOMItem(
        cinta=4.5, argollas=4, hebillas=2, remaches=12, ojalillos=20, varillas=16, panels_count=6, panel_width=20.0, panel_height=40.0, cadenas=2.0, tachas=12, mosquetones=2
    ),
    "mascara": BOMItem(
        cinta=0.8, argollas=2, hebillas=1, remaches=8, ojalillos=0, varillas=0, panels_count=1, panel_width=30.0, panel_height=25.0, cadenas=0.0, tachas=4, mosquetones=0
    ),
    "top_lenceria": BOMItem(
        cinta=1.5, argollas=4, hebillas=2, remaches=8, ojalillos=0, varillas=0, panels_count=2, panel_width=28.0, panel_height=22.0, cadenas=0.2, tachas=4, mosquetones=0
    ),
    "falda_tubo": BOMItem(
        cinta=0.5, argollas=0, hebillas=0, remaches=6, ojalillos=4, varillas=0, panels_count=2, panel_width=45.0, panel_height=55.0, cadenas=0.0, tachas=4, mosquetones=0
    ),
    "cinturon_portaligas": BOMItem(
        cinta=2.2, argollas=4, hebillas=3, remaches=12, ojalillos=0, varillas=0, cadenas=0.5, tachas=8, mosquetones=4
    ),
    "brazaletes": BOMItem(
        cinta=0.6, argollas=0, hebillas=2, remaches=16, ojalillos=0, varillas=0, cadenas=0.0, tachas=10, mosquetones=0
    ),
    "pieza_cadenas": BOMItem(
        cinta=1.0, argollas=8, hebillas=2, remaches=10, ojalillos=0, varillas=0, cadenas=2.5, tachas=6, mosquetones=2
    ),
}

DEFAULT_PRODUCT_NAMES = {
    "arnes": "Arnés pechera Tormenta",
    "arnes_body": "Arnés corporal integral (body harness)",
    "arnes_muslo": "Ligas de muslo con O-ring",
    "arnes_cabeza": "Arnés de cabeza (charol vegano)",
    "choker_dring": "Choker D-ring",
    "collar_cadena": "Collar con cadena y argolla",
    "corset_underbust": "Corset underbust vegano",
    "corset_overbust": "Corset overbust vegano",
    "mascara": "Máscara de performance",
    "top_lenceria": "Top lencería / pechera suave",
    "falda_tubo": "Falda tubo con herrajes",
    "cinturon_portaligas": "Cinturón portaligas con mosquetones",
    "brazaletes": "Brazaletes / muñequeras con remaches",
    "pieza_cadenas": "Pieza / top con cadenas",
}

PRODUCT_LABOR_HOURS_DEFAULT = {
    "arnes": 2.5,
    "arnes_body": 5.0,
    "arnes_muslo": 2.0,
    "arnes_cabeza": 2.0,
    "choker_dring": 1.0,
    "collar_cadena": 1.5,
    "corset_underbust": 4.5,
    "corset_overbust": 6.5,
    "mascara": 1.5,
    "top_lenceria": 2.5,
    "falda_tubo": 3.5,
    "cinturon_portaligas": 2.5,
    "brazaletes": 1.5,
    "pieza_cadenas": 3.0,
}


def _product_to_bom(prod_data: dict) -> BOMItem:
    """Extrae solo campos BOM de un producto del catálogo (ignora metadatos de marca)."""
    payload = {k: v for k, v in prod_data.items() if k in BOM_FIELD_KEYS}
    return BOMItem(**payload)


def get_product_bom(prod_data: dict, variant_id: Optional[str] = None) -> BOMItem:
    """Extrae BOM de un producto del catálogo, considerando bom_override de variante si aplica."""
    if variant_id and isinstance(prod_data.get("variants"), list):
        for v in prod_data["variants"]:
            if isinstance(v, dict) and v.get("id") == variant_id and v.get("bom_override"):
                override = v["bom_override"]
                if isinstance(override, dict):
                    payload = {k: val for k, val in override.items() if k in BOM_FIELD_KEYS}
                    return BOMItem(**payload)
                elif isinstance(override, BOMItem):
                    return override
    return _product_to_bom(prod_data)

# --- PERSISTENCIA DE PRODUCTOS (JSON local) ---

def _load_products() -> Dict[str, dict]:
    products_path = _data_file("products_data.json")
    if not os.path.exists(products_path):
        initial_data = {
            k: {
                "name": DEFAULT_PRODUCT_NAMES.get(k, k),
                "category": "general",
                "description": "",
                "material": "Cuerina/cinta vegana + herrajes",
                "vegan": True,
                "made_to_order": True,
                "core": k in ("arnes", "arnes_body", "mascara", "corset_underbust"),
                **v.model_dump(),
            }
            for k, v in DEFAULT_BOMS.items()
        }
        _save_products(initial_data)
        return initial_data
    try:
        with open(products_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return {}

def _save_products(products: Dict[str, dict]):
    with open(_data_file("products_data.json"), "w", encoding="utf-8") as f:
        json.dump(products, f, ensure_ascii=False, indent=2)

# --- LÓGICA DE ESCALADO ---

SIZE_INDICES = {"S": 0, "M": 1, "L": 2, "XL": 3}
SIZE_NAMES = ["S", "M", "L", "XL"]

def calculate_size_values(
    base_val: float, 
    base_idx: int, 
    target_idx: int, 
    increment: float, 
    factor: float
) -> float:
    """
    Fórmula de escalado textil estándar.
    Puedes personalizar esta función para aplicar reglas no lineales o logarítmicas.
    Por ejemplo, para tejidos muy elásticos, se puede reducir el incremento a mayor talla,
    o aplicar un factor de corrección por elasticidad.
    """
    diff = target_idx - base_idx
    # Regla: Medida final = Medida base + (Diferencia de tallas * Incremento base * Factor de proporcionalidad)
    scaled_val = base_val + (diff * increment * factor)
    return round(max(0.0, scaled_val), 2)

# --- LÓGICA DE CORTE EN ROLLO (NESTING/GRID) ---

def calculate_max_panels_from_roll(
    roll_width: float, 
    roll_length_m: float, 
    panel_w: float, 
    panel_h: float
) -> Dict[str, any]:
    """
    Calcula cuántos rectángulos de panel_w x panel_h caben en un rollo de roll_width x roll_length_m.
    Aplica una optimización Zero Waste de grilla bidireccional simple (normal y rotada).
    """
    if panel_w <= 0 or panel_h <= 0:
        return {"count": 0, "orientation": "none"}
        
    roll_length_cm = roll_length_m * 100.0
    
    # Orientación 1: Ancho del panel alineado al ancho del rollo
    panels_w_normal = math.floor(roll_width / panel_w)
    panels_h_normal = math.floor(roll_length_cm / panel_h)
    count_normal = panels_w_normal * panels_h_normal
    
    # Orientación 2: Alto del panel alineado al ancho del rollo (rotado 90°)
    panels_w_rotated = math.floor(roll_width / panel_h)
    panels_h_rotated = math.floor(roll_length_cm / panel_w)
    count_rotated = panels_w_rotated * panels_h_rotated
    
    if count_normal >= count_rotated:
        return {
            "count": count_normal,
            "orientation": "normal",
            "cols": panels_w_normal,
            "rows": panels_h_normal,
            "used_width": panels_w_normal * panel_w,
            "used_length": panels_h_normal * panel_h / 100.0
        }
    else:
        return {
            "count": count_rotated,
            "orientation": "rotated",
            "cols": panels_w_rotated,
            "rows": panels_h_rotated,
            "used_width": panels_w_rotated * panel_h,
            "used_length": panels_h_rotated * panel_w / 100.0
        }

def calculate_cuerina_consumed_m(panel_width: float, panel_height: float, needed_panels: int) -> float:
    # Ancho del rollo por defecto = 140cm
    ROLL_WIDTH = 140.0
    if needed_panels <= 0 or panel_width <= 0 or panel_height <= 0:
        return 0.0
    
    # Orientación 1: Corte normal
    cols_normal = math.floor(ROLL_WIDTH / panel_width)
    if cols_normal > 0:
        rows_normal = math.ceil(needed_panels / cols_normal)
        len_normal = rows_normal * panel_height / 100.0  # en metros
    else:
        len_normal = float('inf')
        
    # Orientación 2: Corte rotado
    cols_rot = math.floor(ROLL_WIDTH / panel_height)
    if cols_rot > 0:
        rows_rot = math.ceil(needed_panels / cols_rot)
        len_rot = rows_rot * panel_width / 100.0  # en metros
    else:
        len_rot = float('inf')
        
    res = min(len_normal, len_rot)
    if res == float('inf'):
        return 0.0
    return round(res, 2)

# --- PERSISTENCIA DE CLIENTES (JSON local) ---

def _load_clients() -> List[dict]:
    clients_path = _data_file("clients_data.json")
    if not os.path.exists(clients_path):
        return []
    try:
        with open(clients_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return []

def _save_clients(clients: List[dict]):
    with open(_data_file("clients_data.json"), "w", encoding="utf-8") as f:
        json.dump(clients, f, ensure_ascii=False, indent=2)

# --- PERSISTENCIA DE TRANSACCIONES / CASHFLOW ---

def _load_transactions() -> List[dict]:
    transactions_path = _data_file("transactions_data.json")
    if not os.path.exists(transactions_path):
        return []
    try:
        with open(transactions_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return []

def _save_transactions(transactions: List[dict]):
    with open(_data_file("transactions_data.json"), "w", encoding="utf-8") as f:
        json.dump(transactions, f, ensure_ascii=False, indent=2)

# --- RUTAS DE API ---

@app.post("/api/scale")
def scale_patterns(request: PatternScaleRequest):
    if request.base_size not in SIZE_INDICES:
        raise HTTPException(status_code=400, detail="Talla base no válida. Debe ser S, M, L o XL.")
    
    base_idx = SIZE_INDICES[request.base_size]
    results = []
    
    for idx, size_name in enumerate(SIZE_NAMES):
        scaled_bust = calculate_size_values(
            request.bust, base_idx, idx, request.contour_increment, request.scaling_factor
        )
        scaled_underbust = calculate_size_values(
            request.underbust, base_idx, idx, request.contour_increment, request.scaling_factor
        )
        scaled_waist = calculate_size_values(
            request.waist, base_idx, idx, request.contour_increment, request.scaling_factor
        )
        scaled_neck = calculate_size_values(
            request.neck, base_idx, idx, request.neck_increment, request.scaling_factor
        )
        
        results.append({
            "size": size_name,
            "is_base": size_name == request.base_size,
            "bust": scaled_bust,
            "underbust": scaled_underbust,
            "waist": scaled_waist,
            "neck": scaled_neck,
            "diff_from_base": {
                "bust": round(scaled_bust - request.bust, 2),
                "underbust": round(scaled_underbust - request.underbust, 2),
                "waist": round(scaled_waist - request.waist, 2),
                "neck": round(scaled_neck - request.neck, 2),
            }
        })
        
    return {
        "base_size": request.base_size,
        "contour_increment": request.contour_increment,
        "neck_increment": request.neck_increment,
        "scaling_factor": request.scaling_factor,
        "scaled_sizes": results
    }

@app.post("/api/optimize")
def optimize_materials(request: MaterialOptimizeRequest):
    # Determinar el BOM a usar
    if request.product_key == "custom":
        if not request.custom_bom:
            raise HTTPException(status_code=400, detail="Se requiere un BOM personalizado para la opción 'custom'.")
        bom = request.custom_bom
    else:
        products = _load_products()
        if request.product_key not in products:
            raise HTTPException(status_code=400, detail="Producto no reconocido.")
        prod_data = products[request.product_key]
        bom = _product_to_bom(prod_data)
    
    constraints = {}
    
    # 1. Cinta/Cuerina lineal (si el producto la consume)
    if bom.cinta > 0:
        max_by_cinta = math.floor(request.roll_length / bom.cinta)
        constraints["Cinta/Correa (m)"] = {
            "needed_per_unit": bom.cinta,
            "available": request.roll_length,
            "max_units": max_by_cinta
        }

    # 1.2 Cadenas (si el producto la consume)
    if bom.cadenas > 0:
        max_by_cadena = math.floor(request.cadenas / bom.cadenas)
        constraints["Cadena (m)"] = {
            "needed_per_unit": bom.cadenas,
            "available": request.cadenas,
            "max_units": max_by_cadena
        }
        
    # 2. Paneles de material cortados (si el producto los consume)
    panels_info = None
    if bom.panels_count > 0:
        panels_info = calculate_max_panels_from_roll(
            request.roll_width, request.roll_length, bom.panel_width, bom.panel_height
        )
        max_by_panels = math.floor(panels_info["count"] / bom.panels_count)
        constraints["Cuero/Cuerina (paneles)"] = {
            "needed_per_unit": f"{bom.panels_count} de {bom.panel_width}x{bom.panel_height}cm",
            "available": f"Caben {panels_info['count']} paneles en el rollo",
            "max_units": max_by_panels
        }
        
    # 3. Herrajes e insumos de stock
    hardware_items = [
        ("Argollas", bom.argollas, request.argollas),
        ("Hebillas", bom.hebillas, request.hebillas),
        ("Remaches", bom.remaches, request.remaches),
        ("Ojalillos", bom.ojalillos, request.ojalillos),
        ("Varillas", bom.varillas, request.varillas),
        ("Tachas", bom.tachas, request.tachas),
        ("Mosquetones", bom.mosquetones, request.mosquetones),
    ]
    
    for name, needed, stock in hardware_items:
        if needed > 0:
            max_by_item = math.floor(stock / needed)
            constraints[name] = {
                "needed_per_unit": needed,
                "available": stock,
                "max_units": max_by_item
            }
            
    if not constraints:
        raise HTTPException(status_code=400, detail="El producto seleccionado no consume ningún insumo registrado.")
        
    # Calcular unidades máximas que se pueden fabricar
    max_units = min(info["max_units"] for info in constraints.values())
    
    # Identificar el cuello de botella
    bottlenecks = [name for name, info in constraints.items() if info["max_units"] == max_units]
    
    # Calcular stock sobrante y métricas Zero Waste
    leftover = {}
    for name, info in constraints.items():
        if name == "Cinta/Correa (m)":
            leftover[name] = round(request.roll_length - (max_units * bom.cinta), 2)
        elif name == "Cadena (m)":
            leftover[name] = round(request.cadenas - (max_units * bom.cadenas), 2)
        elif name == "Cuero/Cuerina (paneles)":
            if panels_info:
                leftover[name] = panels_info["count"] - (max_units * bom.panels_count)
        else:
            needed = next(item[1] for item in hardware_items if item[0] == name)
            leftover[name] = info["available"] - (max_units * needed)
            
    # Métrica de desperdicio de tela
    waste_metrics = None
    if bom.panels_count > 0 and panels_info:
        total_roll_area = request.roll_width * (request.roll_length * 100.0) # cm²
        used_panel_area = bom.panel_width * bom.panel_height # cm² per panel
        total_used_area = max_units * bom.panels_count * used_panel_area # cm²
        
        waste_area = total_roll_area - total_used_area
        waste_percent = (waste_area / total_roll_area) * 100.0 if total_roll_area > 0 else 0.0
        
        waste_metrics = {
            "total_roll_area_m2": round(total_roll_area / 10000.0, 3),
            "used_area_m2": round(total_used_area / 10000.0, 3),
            "waste_area_m2": round(waste_area / 10000.0, 3),
            "waste_percentage": round(waste_percent, 1),
            "packing_layout": {
                "cols": panels_info.get("cols", 0),
                "rows": panels_info.get("rows", 0),
                "orientation": panels_info.get("orientation", "normal"),
                "total_panels_fit": panels_info.get("count", 0),
                "used_panels": max_units * bom.panels_count
            }
        }

    return {
        "product_key": request.product_key,
        "max_units": max_units,
        "bottlenecks": bottlenecks,
        "constraints": constraints,
        "leftover_inventory": leftover,
        "waste_optimization": waste_metrics
    }

# --- COTIZADOR / PRESUPUESTO ---

@app.post("/api/quote")
def generate_quote(request: QuoteRequest):
    """Genera un presupuesto detallado con desglose de costos para una prenda."""
    if request.product_key == "custom":
        if not request.custom_bom:
            raise HTTPException(status_code=400, detail="Se requiere un BOM personalizado.")
        bom = request.custom_bom
    else:
        products = _load_products()
        if request.product_key not in products:
            raise HTTPException(status_code=400, detail="Producto no reconocido.")
        prod_data = products[request.product_key]
        bom = get_product_bom(prod_data, request.variant_id)
    
    p = request.pricing
    breakdown = []
    
    # Cinta/Correa
    if bom.cinta > 0:
        cost = round(bom.cinta * p.cost_cinta_per_m, 2)
        breakdown.append({"item": "Cinta/Correa", "qty": f"{bom.cinta} m", "unit_cost": p.cost_cinta_per_m, "subtotal": cost})
        
    # Cadena
    if bom.cadenas > 0:
        cost = round(bom.cadenas * p.cost_cadena_per_m, 2)
        breakdown.append({"item": "Cadena Metálica", "qty": f"{bom.cadenas} m", "unit_cost": p.cost_cadena_per_m, "subtotal": cost})
    
    # Paneles de cuero (costo por m²)
    if bom.panels_count > 0:
        area_m2 = (bom.panel_width * bom.panel_height / 10000.0) * bom.panels_count
        cost = round(area_m2 * p.cost_panel_per_m2, 2)
        breakdown.append({"item": f"Cuero ({bom.panels_count} paneles {bom.panel_width}x{bom.panel_height}cm)", "qty": f"{round(area_m2, 4)} m²", "unit_cost": p.cost_panel_per_m2, "subtotal": cost})
    
    # Herrajes
    hardware = [
        ("Argollas", bom.argollas, p.cost_argolla),
        ("Hebillas", bom.hebillas, p.cost_hebilla),
        ("Remaches", bom.remaches, p.cost_remache),
        ("Ojalillos", bom.ojalillos, p.cost_ojalillo),
        ("Varillas", bom.varillas, p.cost_varilla),
        ("Tachas", bom.tachas, p.cost_tacha),
        ("Mosquetones", bom.mosquetones, p.cost_mosqueton),
    ]
    for name, qty, unit_cost in hardware:
        if qty > 0:
            cost = round(qty * unit_cost, 2)
            breakdown.append({"item": name, "qty": f"{qty} uds", "unit_cost": unit_cost, "subtotal": cost})
    
    total_materials = sum(item["subtotal"] for item in breakdown)
    labor_cost = round(p.labor_hours * p.labor_rate_per_hour, 2)
    subtotal = round(total_materials + labor_cost, 2)
    profit = round(subtotal * (p.profit_margin_percent / 100.0), 2)
    suggested_price = round(subtotal + profit, 2)
    
    return {
        "product_key": request.product_key,
        "breakdown": breakdown,
        "total_materials": total_materials,
        "labor": {"hours": p.labor_hours, "rate": p.labor_rate_per_hour, "total": labor_cost},
        "subtotal": subtotal,
        "profit_margin_percent": p.profit_margin_percent,
        "profit_amount": profit,
        "suggested_retail_price": suggested_price
    }

# --- PRODUCTOS DE CATALOGO (CRUD) ---

class ProductVariant(BaseModel):
    id: str = Field(..., description="ID único de la variante")
    name: str = Field(..., description="Nombre de la variante")
    material: str = Field("", description="Material específico de la variante")
    hardware_color: str = Field("", description="Color o acabado de herrajes")
    color_hex: str = Field("#c5a059", description="Color hexadecimal para vista previa")
    image_url: str = Field("", description="URL de la imagen de referencia")
    bom_override: Optional[BOMItem] = None
    price_override: Optional[float] = None


class ProductCreate(BaseModel):
    key: str = Field(..., description="Clave única del producto")
    name: str = Field(..., description="Nombre del producto")
    bom: BOMItem
    category: str = "general"
    description: str = ""
    material: str = "Cuerina/cinta vegana + herrajes"
    vegan: bool = True
    made_to_order: bool = True
    core: bool = False
    variants: List[ProductVariant] = Field(default_factory=list)


class ProductUpdate(BaseModel):
    """Actualización de ficha: BOM + metadatos de marca (campos opcionales)."""
    name: Optional[str] = None
    category: Optional[str] = None
    description: Optional[str] = None
    material: Optional[str] = None
    vegan: Optional[bool] = None
    made_to_order: Optional[bool] = None
    variants: Optional[List[ProductVariant]] = None
    # BOM fields (mismo shape que BOMItem; opcionales para no forzar todo)
    cinta: Optional[float] = None
    argollas: Optional[int] = None
    hebillas: Optional[int] = None
    remaches: Optional[int] = None
    ojalillos: Optional[int] = None
    varillas: Optional[int] = None
    cadenas: Optional[float] = None
    tachas: Optional[int] = None
    mosquetones: Optional[int] = None
    panels_count: Optional[int] = None
    panel_width: Optional[float] = None
    panel_height: Optional[float] = None


@app.get("/api/products")
def list_products():
    return _load_products()

@app.post("/api/products", status_code=201)
def create_product(product: ProductCreate):
    products = _load_products()
    if product.key in products:
        raise HTTPException(status_code=400, detail="Ya existe un producto con esa clave.")
    
    variants_dump = [v.model_dump() for v in product.variants] if product.variants else []
    products[product.key] = {
        "name": product.name,
        "category": product.category or "general",
        "description": product.description or "",
        "material": product.material or "",
        "vegan": product.vegan,
        "made_to_order": product.made_to_order,
        "core": product.core,
        "variants": variants_dump,
        **product.bom.model_dump(),
    }
    _save_products(products)
    return {"key": product.key, **products[product.key]}

@app.put("/api/products/{product_key}")
def update_product(product_key: str, product: dict):
    """Acepta BOM plano (legacy) o ProductUpdate con metadatos de marca."""
    products = _load_products()
    if product_key not in products:
        raise HTTPException(status_code=404, detail="Producto no encontrado.")

    existing = dict(products[product_key])
    # Si viene envuelto como { bom: {...}, name, category } del frontend nuevo
    if isinstance(product.get("bom"), dict):
        bom_data = product["bom"]
        meta = {k: product[k] for k in ("name", "category", "description", "material", "vegan", "made_to_order", "core", "variants") if k in product}
        merged = {**existing, **meta, **bom_data}
    else:
        # Plano: puede ser solo BOM o campos mezclados
        merged = {**existing, **product}
        if "name" not in product:
            merged["name"] = existing.get("name", product_key)

    # Conservar core si ya era base
    if existing.get("core"):
        merged["core"] = True

    products[product_key] = merged
    _save_products(products)
    return {"key": product_key, **products[product_key]}

@app.delete("/api/products/{product_key}")
def delete_product(product_key: str):
    products = _load_products()
    if product_key not in products:
        raise HTTPException(status_code=404, detail="Producto no encontrado.")
    # Productos core de Tormenta (o claves históricas base) no se borran
    prod = products.get(product_key, {})
    if prod.get("core") or product_key in ("arnes", "mascara", "corset_underbust", "arnes_body"):
        raise HTTPException(
            status_code=400,
            detail="No se pueden borrar las fichas base del catálogo Tormenta.",
        )
    del products[product_key]
    _save_products(products)
    return {"deleted": True, "key": product_key}

# --- FICHAS DE CLIENTE (CRUD) ---

@app.get("/api/clients")
def list_clients():
    return _load_clients()

@app.get("/api/clients/pin/{pin}")
def get_client_by_pin(pin: str = Path(..., min_length=4, max_length=8, pattern=r"^[0-9]{4,8}$")):
    clients = _load_clients()
    for c in clients:
        if c.get("pin") == pin:
            return c
    raise HTTPException(status_code=404, detail="Cliente no encontrado.")

@app.post("/api/clients", status_code=201)
def create_client(client: ClientCreate):
    clients = _load_clients()
    now = datetime.now().isoformat()
    new_client = {
        "id": str(uuid.uuid4())[:8],
        **client.model_dump(),
        "created_at": now,
        "updated_at": now
    }
    clients.append(new_client)
    _save_clients(clients)
    return new_client

@app.put("/api/clients/{client_id}")
def update_client(client_id: str, client: ClientCreate):
    clients = _load_clients()
    for i, c in enumerate(clients):
        if c["id"] == client_id:
            clients[i] = {
                **c,
                **client.model_dump(),
                "updated_at": datetime.now().isoformat()
            }
            _save_clients(clients)
            return clients[i]
    raise HTTPException(status_code=404, detail="Cliente no encontrado.")

@app.delete("/api/clients/{client_id}")
def delete_client(client_id: str):
    clients = _load_clients()
    original_len = len(clients)
    clients = [c for c in clients if c["id"] != client_id]
    if len(clients) == original_len:
        raise HTTPException(status_code=404, detail="Cliente no encontrado.")
    _save_clients(clients)
    return {"deleted": True, "id": client_id}


# --- PERSISTENCIA DE PRODUCCIÓN (JSON local) ---

def _load_production() -> List[dict]:
    production_path = _data_file("production_data.json")
    if not os.path.exists(production_path):
        return []
    try:
        with open(production_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return []

def _save_production(records: List[dict]):
    with open(_data_file("production_data.json"), "w", encoding="utf-8") as f:
        json.dump(records, f, ensure_ascii=False, indent=2)


def calculate_max_strips_from_roll(
    roll_width: float, 
    roll_length_m: float, 
    strip_w: float, 
    strip_h: float
) -> Dict[str, any]:
    """
    Calcula cuántas tiras de strip_w x strip_h caben en un rollo de roll_width x roll_length_m.
    Compara orientación longitudinal vs transversal.
    """
    if strip_w <= 0 or strip_h <= 0:
        return {"count": 0, "orientation": "none"}
        
    roll_length_cm = roll_length_m * 100.0
    
    # Orientación 1: Corte longitudinal (ancho tira paralelo a ancho rollo)
    strips_w_normal = math.floor(roll_width / strip_w)
    strips_h_normal = math.floor(roll_length_cm / strip_h)
    count_normal = strips_w_normal * strips_h_normal
    
    # Orientación 2: Corte transversal (largo tira paralelo a ancho rollo)
    strips_w_rotated = math.floor(roll_width / strip_h)
    strips_h_rotated = math.floor(roll_length_cm / strip_w)
    count_rotated = strips_w_rotated * strips_h_rotated
    
    if count_normal >= count_rotated:
        return {
            "count": count_normal,
            "orientation": "longitudinal",
            "cols": strips_w_normal,
            "rows": strips_h_normal,
            "used_width": strips_w_normal * strip_w,
            "used_length": strips_h_normal * strip_h / 100.0
        }
    else:
        return {
            "count": count_rotated,
            "orientation": "transversal",
            "cols": strips_w_rotated,
            "rows": strips_h_rotated,
            "used_width": strips_w_rotated * strip_h,
            "used_length": strips_h_rotated * strip_w / 100.0
        }


@app.post("/api/optimize/strips")
def optimize_strips(request: StripOptimizeRequest):
    """Calcula el corte de tiras desde un rollo."""
    info = calculate_max_strips_from_roll(
        request.roll_width, request.roll_length, request.strip_width, request.strip_length
    )
    
    if info["count"] == 0:
        return {
            "count": 0,
            "orientation": "none",
            "strips_possible": 0,
            "is_sufficient": False,
            "waste_percentage": 100.0
        }
        
    strips_fit = info["count"]
    is_sufficient = strips_fit >= request.strips_needed
    
    # Métrica de desperdicio
    total_roll_area = request.roll_width * (request.roll_length * 100.0)
    used_strip_area = request.strip_width * request.strip_length
    total_used_area = min(request.strips_needed, strips_fit) * used_strip_area
    waste_area = total_roll_area - total_used_area
    waste_percent = (waste_area / total_roll_area) * 100.0
    
    return {
        "packing": info,
        "strips_needed": request.strips_needed,
        "strips_possible": strips_fit,
        "is_sufficient": is_sufficient,
        "waste_percentage": round(waste_percent, 1),
        "total_roll_area_m2": round(total_roll_area / 10000.0, 3),
        "used_area_m2": round(total_used_area / 10000.0, 3),
        "waste_area_m2": round(waste_area / 10000.0, 3),
        "shortage": max(0, request.strips_needed - strips_fit)
    }


@app.post("/api/optimize/batch")
def optimize_batch(request: BatchProductionRequest):
    """Evalúa la viabilidad de fabricar un lote completo de múltiples productos."""
    total_cinta = 0.0
    total_cadenas = 0.0
    total_argollas = 0
    total_hebillas = 0
    total_remaches = 0
    total_ojalillos = 0
    total_varillas = 0
    total_tachas = 0
    total_mosquetones = 0
    total_labor_hours = 0.0
    
    PRODUCT_LABOR_HOURS = PRODUCT_LABOR_HOURS_DEFAULT
    
    panel_requirements = []
    
    for item in request.items:
        if item.quantity <= 0:
            continue
        if item.product_key == "custom":
            if not item.custom_bom:
                raise HTTPException(status_code=400, detail="Falta BOM personalizado para producto custom.")
            bom = item.custom_bom
        else:
            products = _load_products()
            if item.product_key not in products:
                raise HTTPException(status_code=400, detail=f"Producto '{item.product_key}' no reconocido.")
            prod_data = products[item.product_key]
            bom = _product_to_bom(prod_data)
            
        qty = item.quantity
        total_cinta += bom.cinta * qty
        total_argollas += bom.argollas * qty
        total_hebillas += bom.hebillas * qty
        total_remaches += bom.remaches * qty
        total_ojalillos += bom.ojalillos * qty
        total_varillas += bom.varillas * qty
        total_cadenas += bom.cadenas * qty
        total_tachas += bom.tachas * qty
        total_mosquetones += bom.mosquetones * qty
        
        labor_hours_per_unit = PRODUCT_LABOR_HOURS.get(item.product_key, 3.0)
        total_labor_hours += labor_hours_per_unit * qty
        
        if bom.panels_count > 0:
            panel_requirements.append({
                "product": item.product_key,
                "width": bom.panel_width,
                "height": bom.panel_height,
                "needed_count": bom.panels_count * qty
            })
            
    status = {}
    is_viable = True
    shortages = {}
    
    hardware = [
        ("Cinta/Correa (m)", total_cinta, request.roll_length),
        ("Cadena (m)", total_cadenas, request.cadenas),
        ("Argollas", total_argollas, request.argollas),
        ("Hebillas", total_hebillas, request.hebillas),
        ("Remaches", total_remaches, request.remaches),
        ("Ojalillos", total_ojalillos, request.ojalillos),
        ("Varillas", total_varillas, request.varillas),
        ("Tachas", total_tachas, request.tachas),
        ("Mosquetones", total_mosquetones, request.mosquetones),
    ]
    
    for name, needed, available in hardware:
        if needed > 0:
            ok = available >= needed
            status[name] = {
                "needed": round(needed, 2),
                "available": round(available, 2),
                "ok": ok
            }
            if not ok:
                is_viable = False
                shortages[name] = round(needed - available, 2)
                
    panels_status = []
    for req in panel_requirements:
        fit_info = calculate_max_panels_from_roll(
            request.roll_width, request.roll_length, req["width"], req["height"]
        )
        ok = fit_info["count"] >= req["needed_count"]
        panels_status.append({
            "product": req["product"],
            "width": req["width"],
            "height": req["height"],
            "needed": req["needed_count"],
            "available_in_roll": fit_info["count"],
            "ok": ok
        })
        if not ok:
            is_viable = False
            shortages[f"Paneles ({req['width']}x{req['height']}cm)"] = req["needed_count"] - fit_info["count"]
            
    estimated_days = round(total_labor_hours / 8.0, 1)
    return {
        "is_viable": is_viable,
        "hardware_status": status,
        "panels_status": panels_status,
        "shortages": shortages,
        "total_labor_hours": round(total_labor_hours, 1),
        "estimated_days": estimated_days
    }


@app.get("/api/production")
def get_production_history():
    """Retorna el historial de producción."""
    return _load_production()


@app.post("/api/production", status_code=201)
def add_production_record(record: ProductionRecord):
    """Agrega un registro de producción al historial y descuenta automáticamente del inventario.

    El descuento de BOM usa la función compartida `deduct_bom_for_product` (D2).
    """
    # 1. Descontar stock vía helper compartido (si hay catálogo)
    if record.product_key and record.product_key != "custom":
        deduct_bom_for_product(
            product_key=record.product_key,
            quantity=record.quantity,
            reference=f"Confección de {record.quantity}x {record.product_name}",
        )

    # 2. Guardar registro de producción
    records = _load_production()
    new_record = {
        "id": str(uuid.uuid4())[:8],
        "date": datetime.now().isoformat(),
        **record.model_dump()
    }
    records.append(new_record)
    _save_production(records)
    return new_record



@app.get("/api/trends")
def get_trends():
    """Busca tendencias de moda alternativa en tiempo real usando RSS de La Carmina y Google News."""
    feeds = [
        ("La Carmina Blog", "https://www.lacarmina.com/blog/feed/"),
        ("Google News - Tendencias", "https://news.google.com/rss/search?q=gothic+fashion+OR+latex+fashion+OR+fetish+fashion&hl=es-419&gl=AR&ceid=AR:es-419")
    ]
    
    articles = []
    STOPWORDS = {
        "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "en", "para", "por", 
        "con", "y", "o", "a", "al", "is", "of", "in", "to", "and", "the", "for", "on", "with", "a", "an",
        "new", "moda", "fashion", "trends", "news", "trend", "style", "subculture", "blog", "en", "como", "mas"
    }
    
    word_counts = {}
    
    for source_name, url in feeds:
        try:
            req = urllib.request.Request(
                url, 
                headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AntigravityClient/1.0'}
            )
            with urllib.request.urlopen(req, timeout=3.5) as response:
                xml_data = response.read()
                
            root = ET.fromstring(xml_data)
            for item in root.findall('.//item')[:8]:
                title_elem = item.find('title')
                link_elem = item.find('link')
                if title_elem is None or title_elem.text is None:
                    continue
                title = title_elem.text
                link = link_elem.text if link_elem is not None else "#"
                pub_date = item.find('pubDate').text if item.find('pubDate') is not None else ""
                
                if pub_date:
                    try:
                        pub_date = pub_date.split(" +")[0].split(" -")[0]
                    except Exception:
                        pass
                
                articles.append({
                    "title": title,
                    "link": link,
                    "pub_date": pub_date,
                    "source": source_name
                })
                
                clean_title = title.lower()
                for char in '.,;:!?()"\'[]-':
                    clean_title = clean_title.replace(char, ' ')
                words = clean_title.split()
                for w in words:
                    if len(w) > 2 and w not in STOPWORDS and not w.isdigit():
                        word_counts[w] = word_counts.get(w, 0) + 1
        except Exception:
            pass
            
    if not articles:
        articles = [
            {"title": "How to Style a Corset: The Ultimate Corsetry Fashion Guide", "link": "https://www.harpersbazaar.com/fashion/trends/a39563229/how-to-style-a-corset/", "pub_date": "Harper's BAZAAR", "source": "Harper's BAZAAR"},
            {"title": "Why Gothic Fashion and Dark Romanticism Rule Modern Runway Aesthetics", "link": "https://www.dazeddigital.com/fashion", "pub_date": "Dazed Digital", "source": "Dazed Digital"},
            {"title": "Metal Hardware & Harness Styling in Modern Underground Fashion Editorials", "link": "https://www.kaltblut-magazine.com/", "pub_date": "KALTBLUT Magazine", "source": "KALTBLUT Magazine"},
            {"title": "Tormenta Indumentaria: Vestuario Neopunk, Corsetería y Performance en Chile", "link": "https://www.instagram.com/tormenta_indumentaria/", "pub_date": "@tormenta_indumentaria", "source": "Instagram Oficial"},
            {"title": "Nu-Goth & Industrial Dark Fashion Trends: Style Guide & Streetwear", "link": "https://www.impericon.com/en/gothic-fashion.html", "pub_date": "Impericon Magazine", "source": "Impericon"},
            {"title": "Tokyo Gothic & Cyberpunk Subculture: Alternative Fashion & Harajuku Guide", "link": "https://lacarmina.com/blog/2026/06/tokyo-japan-goth-metal-rock-bars-guide-nanzuka-taken-guinea-pig/", "pub_date": "La Carmina Blog", "source": "La Carmina Blog"},
            {"title": "The Evolution of Corsetry: From Restriction to Liberation & Leatherwork", "link": "https://www.vogue.com/article/vivienne-westwood-corset-history-fashion", "pub_date": "Vogue Magazine", "source": "Vogue"},
            {"title": "Slow Fashion y Confección Artesanal: El resurgimiento del diseño Zero Waste", "link": "https://fashionunited.es/", "pub_date": "FashionUnited", "source": "FashionUnited"}
        ]
        word_counts = {
            "latex": 18, "gothic": 15, "harness": 14, "leather": 12, "corset": 10, 
            "hardware": 9, "cyberpunk": 8, "fetish": 12, "artesanal": 7, "gothcore": 8,
            "cuero": 11, "hecho-a-mano": 8, "slow-fashion": 10, "argollas": 6, "hebillas": 6
        }
        
    sorted_tags = sorted(word_counts.items(), key=lambda x: x[1], reverse=True)[:20]
    tags = [{"text": tag, "weight": count} for tag, count in sorted_tags]
    
    return {
        "articles": articles[:12],
        "tags": tags
    }


@app.get("/api/trends/search")
def search_trends(q: str = Query(..., min_length=2)):
    """Busca noticias de moda alternativa en tiempo real usando RSS de Google News."""
    encoded_q = urllib.parse.quote(q)
    url = f"https://news.google.com/rss/search?q={encoded_q}+fashion&hl=es-419&gl=AR&ceid=AR:es-419"
    articles = []
    
    try:
        req = urllib.request.Request(
            url,
            headers={'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AntigravityClient/1.0'}
        )
        with urllib.request.urlopen(req, timeout=4.0) as response:
            xml_data = response.read()
            
        root = ET.fromstring(xml_data)
        for item in root.findall('.//item')[:12]:
            title_elem = item.find('title')
            link_elem = item.find('link')
            if title_elem is None or title_elem.text is None:
                continue
            title = title_elem.text
            link = link_elem.text if link_elem is not None else "#"
            pub_date = item.find('pubDate').text if item.find('pubDate') is not None else ""
            
            source_elem = item.find('source')
            source_name = source_elem.text if (source_elem is not None and source_elem.text) else "Prensa Moda"
            
            articles.append({
                "id": len(articles) + 1,
                "title": title,
                "link": link,
                "pub_date": pub_date,
                "source": source_name,
                "category": "all",
                "snippet": f"Noticia en tiempo real rastreada sobre '{q}'."
            })
    except Exception:
        pass
        
    return {
        "query": q,
        "articles": articles
    }



# --- PERSISTENCIA DE INVENTARIO (JSON local) ---

DEFAULT_INVENTORY = [
    {"item_key": "argollas", "name": "Argollas metálicas", "stock": 100, "min_stock": 20, "unit": "uds"},
    {"item_key": "hebillas", "name": "Hebillas reguladoras", "stock": 80, "min_stock": 15, "unit": "uds"},
    {"item_key": "remaches", "name": "Remaches de unión", "stock": 300, "min_stock": 50, "unit": "uds"},
    {"item_key": "ojalillos", "name": "Ojalillos metálicos", "stock": 200, "min_stock": 30, "unit": "uds"},
    {"item_key": "varillas", "name": "Varillas de soporte", "stock": 50, "min_stock": 10, "unit": "uds"},
    {"item_key": "cadenas", "name": "Cadenas metálicas", "stock": 10.0, "min_stock": 2.0, "unit": "metros"},
    {"item_key": "tachas", "name": "Tachas decorativas", "stock": 150, "min_stock": 25, "unit": "uds"},
    {"item_key": "mosquetones", "name": "Mosquetones de enganche", "stock": 40, "min_stock": 8, "unit": "uds"},
    {"item_key": "cinta", "name": "Cinta/Correa", "stock": 20.0, "min_stock": 5.0, "unit": "metros"},
    {"item_key": "cuerina_rollo", "name": "Cuerina vegana en rollo", "stock": 15.0, "min_stock": 3.0, "unit": "metros"},
    {"item_key": "charol_rollo", "name": "Charol vegano en rollo", "stock": 8.0, "min_stock": 2.0, "unit": "metros"},
]


class InventoryItem(BaseModel):
    item_key: str
    name: str
    stock: float
    min_stock: float
    unit: str


class InventoryUpdate(BaseModel):
    quantity: float
    reason: str = ""


def _load_inventory() -> List[dict]:
    inventory_path = _data_file("inventory_data.json")
    if not os.path.exists(inventory_path):
        _save_inventory(DEFAULT_INVENTORY)
        return [item.copy() for item in DEFAULT_INVENTORY]
    try:
        with open(inventory_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return [item.copy() for item in DEFAULT_INVENTORY]


def _save_inventory(items: List[dict]):
    with open(_data_file("inventory_data.json"), "w", encoding="utf-8") as f:
        json.dump(items, f, ensure_ascii=False, indent=2)


# --- PERSISTENCIA DE MOVIMIENTOS DE INVENTARIO (JSON local) ---

class InventoryMovement(BaseModel):
    id: str
    item_key: str
    quantity: float
    movement_type: str
    reference: str = ""
    date: str

def _load_movements() -> List[dict]:
    movements_path = _data_file("inventory_movements_data.json")
    if not os.path.exists(movements_path):
        return []
    try:
        with open(movements_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return []

def _save_movements(movements: List[dict]):
    with open(_data_file("inventory_movements_data.json"), "w", encoding="utf-8") as f:
        json.dump(movements, f, ensure_ascii=False, indent=2)

def _log_movement(item_key: str, quantity: float, movement_type: str, reference: str = ""):
    movements = _load_movements()
    now = datetime.now().isoformat()
    new_movement = {
        "id": str(uuid.uuid4())[:8],
        "item_key": item_key,
        "quantity": quantity,
        "movement_type": movement_type,
        "reference": reference,
        "date": now
    }
    movements.append(new_movement)
    _save_movements(movements)
    return new_movement


def _bom_requirements(product_key: str, quantity: int, variant_id: Optional[str] = None) -> Dict[str, float]:
    """Calcula insumos requeridos (item_key → qty) para quantity unidades del producto, considerando variante."""
    if quantity < 1:
        raise HTTPException(status_code=400, detail="La cantidad debe ser al menos 1.")
    products = _load_products()
    if product_key not in products:
        raise HTTPException(
            status_code=400,
            detail=f"Producto '{product_key}' no encontrado en el catálogo para descontar stock.",
        )
    prod_data = products[product_key]
    bom = get_product_bom(prod_data, variant_id)
    needed: Dict[str, float] = {
        "cinta": round(bom.cinta * quantity, 2),
        "cadenas": round(bom.cadenas * quantity, 2),
        "argollas": bom.argollas * quantity,
        "hebillas": bom.hebillas * quantity,
        "remaches": bom.remaches * quantity,
        "ojalillos": bom.ojalillos * quantity,
        "varillas": bom.varillas * quantity,
        "tachas": bom.tachas * quantity,
        "mosquetones": bom.mosquetones * quantity,
    }
    if bom.panels_count > 0 and bom.panel_width > 0 and bom.panel_height > 0:
        needed["cuerina_rollo"] = calculate_cuerina_consumed_m(
            bom.panel_width, bom.panel_height, bom.panels_count * quantity
        )
    return {k: v for k, v in needed.items() if v and v > 0}


def check_bom_stock(product_key: str, quantity: int, variant_id: Optional[str] = None) -> List[str]:
    """Devuelve lista de faltantes legibles; vacía si el stock alcanza."""
    needed = _bom_requirements(product_key, quantity, variant_id)
    if not needed:
        return []
    inventory = _load_inventory()
    inventory_dict = {item["item_key"]: item for item in inventory}
    shortages: List[str] = []
    for key, qty in needed.items():
        inv_item = inventory_dict.get(key)
        if not inv_item:
            shortages.append(f"Insumo '{key}' no encontrado en inventario")
        elif inv_item["stock"] < qty:
            shortages.append(
                f"{inv_item['name']} (falta {round(qty - inv_item['stock'], 2)} {inv_item['unit']})"
            )
    return shortages


def deduct_bom_for_product(
    product_key: str,
    quantity: int,
    reference: str = "",
    variant_id: Optional[str] = None,
) -> List[dict]:
    """Descuenta el BOM del inventario y registra movimientos tipo produccion.

    Usado por POST /api/production y por la transición de orden a `terminado` (D2/D3).
    Raises HTTPException 400 si falta stock (no muta inventario en ese caso).
    Returns: lista de movimientos creados.
    """
    if not product_key or product_key == "custom":
        return []

    shortages = check_bom_stock(product_key, quantity, variant_id)
    if shortages:
        raise HTTPException(
            status_code=400,
            detail="Falta stock de materiales: " + ", ".join(shortages),
        )

    needed = _bom_requirements(product_key, quantity, variant_id)
    if not needed:
        return []

    inventory = _load_inventory()
    inventory_dict = {item["item_key"]: item for item in inventory}
    movements_created: List[dict] = []
    ref = reference or f"Producción {quantity}x {product_key}"

    for key, qty in needed.items():
        inventory_dict[key]["stock"] = round(inventory_dict[key]["stock"] - qty, 2)
        mov = _log_movement(
            item_key=key,
            quantity=-qty,
            movement_type="produccion",
            reference=ref,
        )
        movements_created.append(mov)

    _save_inventory(list(inventory_dict.values()))
    return movements_created


def _create_production_from_order(order: dict) -> dict:
    """Crea un registro de producción a partir de una orden terminada."""
    qty = int(order.get("quantity") or 1)
    materials = float(order.get("materials_cost_snapshot") or 0)
    labor = float(order.get("labor_cost_snapshot") or 0)
    retail = float(
        order.get("retail_price_snapshot")
        or order.get("quoted_price")
        or 0
    )
    profit = round(retail - materials - labor, 2)
    new_record = {
        "id": str(uuid.uuid4())[:8],
        "date": datetime.now().isoformat(),
        "product_name": order.get("product_name") or order.get("product_key") or "Prenda",
        "quantity": qty,
        "materials_cost": materials,
        "labor_cost": labor,
        "retail_price": retail,
        "profit": profit,
        "product_key": order.get("product_key"),
        "order_id": order.get("id"),
    }
    records = _load_production()
    records.append(new_record)
    _save_production(records)
    return new_record


# --- PERSISTENCIA DE PROVEEDORES (JSON local) ---

class SupplierCreate(BaseModel):
    name: str
    contact: str = ""
    notes: str = ""
    prices: Dict[str, float] = {}


class SupplierResponse(SupplierCreate):
    id: str
    created_at: str


def _load_suppliers() -> List[dict]:
    suppliers_path = _data_file("suppliers_data.json")
    if not os.path.exists(suppliers_path):
        return []
    try:
        with open(suppliers_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, IOError):
        return []


def _save_suppliers(suppliers: List[dict]):
    with open(_data_file("suppliers_data.json"), "w", encoding="utf-8") as f:
        json.dump(suppliers, f, ensure_ascii=False, indent=2)


# --- PERSISTENCIA DE PEDIDOS / ÓRDENES (JSON local) ---


VALID_ORDER_STATUSES = {"pendiente", "en_confeccion", "terminado", "entregado"}
# "adelanto" = uso Chile (antes "seña" en Argentina). Se aceptan ambos al leer.
VALID_PAYMENT_STATUSES = {"sin_pago", "adelanto", "pagado", "seña"}


class OrderCreate(BaseModel):
    """Pedido de taller. Campos nuevos son opcionales con defaults (migración suave)."""
    client_id: str = ""
    client_name: str
    product_key: str
    product_name: str
    variant_id: Optional[str] = ""
    variant_name: Optional[str] = ""
    quantity: int = Field(1, ge=1)
    size: str = "M"
    custom_notes: str = ""
    notes: str = ""  # alias amigable; se fusiona con custom_notes al persistir
    quoted_price: float = 0
    due_date: str = ""
    status: str = "pendiente"
    # Pagos embebidos (v2.1)
    deposit_amount: float = Field(0, ge=0)
    deposit_date: Optional[str] = None
    amount_paid_total: float = Field(0, ge=0)
    payment_status: str = "sin_pago"
    # Snapshots del cotizador
    materials_cost_snapshot: Optional[float] = None
    labor_cost_snapshot: Optional[float] = None
    retail_price_snapshot: Optional[float] = None
    # Orquestación stock / producción (D2–D3)
    stock_deducted: bool = False
    production_id: Optional[str] = None
    # WhatsApp
    contact_phone: str = ""
    whatsapp_ready_sent_at: Optional[str] = None
    # Despacho y Envío
    tracking_number: str = ""
    shipping_agency: str = ""


class OrderResponse(OrderCreate):
    id: str
    created_at: str
    updated_at: str
    balance_amount: float = 0


class OrderStatusUpdate(BaseModel):
    status: str


class OrderFromQuoteCreate(BaseModel):
    client_id: Optional[str] = ""
    client_name: Optional[str] = ""
    product_key: str
    product_name: Optional[str] = ""
    variant_id: Optional[str] = ""
    variant_name: Optional[str] = ""
    quantity: int = Field(1, ge=1)
    size: str = "M"
    quoted_price: float = Field(0, ge=0)
    deposit_amount: float = Field(0, ge=0)
    due_date: str = ""
    materials_cost_snapshot: Optional[float] = None
    labor_cost_snapshot: Optional[float] = None
    retail_price_snapshot: Optional[float] = None
    notes: str = ""
    custom_notes: str = ""
    contact_phone: str = ""


def _compute_payment_fields(
    quoted_price: float,
    deposit_amount: float,
    amount_paid_total: float = 0.0,
    payment_status: Optional[str] = None,
) -> dict:
    """Calcula saldo y payment_status de forma consistente.

    Reglas:
    - amount_paid_total: si no se envía (>0), usa deposit_amount como cobro inicial.
    - payment_status: se recalcula salvo que ya sea un valor válido y se quiera forzar
      (en create/update siempre recalculamos desde montos).
    """
    quoted = float(quoted_price or 0)
    deposit = float(deposit_amount or 0)
    paid = float(amount_paid_total or 0)
    if paid <= 0 and deposit > 0:
        paid = deposit
    # No pagar de más en el cálculo de saldo mostrado
    balance = round(max(0.0, quoted - paid), 2)

    if quoted <= 0 and paid <= 0:
        status = "sin_pago"
    elif paid <= 0:
        status = "sin_pago"
    elif quoted > 0 and paid + 0.009 >= quoted:
        status = "pagado"
    else:
        status = "adelanto"

    # Si el cliente forzó un status válido y montos son 0, respetar solo sin_pago
    if payment_status in VALID_PAYMENT_STATUSES and quoted <= 0 and paid <= 0:
        status = payment_status if payment_status == "sin_pago" else status

    # Normalizar legacy argentino → chileno
    if status == "seña":
        status = "adelanto"

    return {
        "deposit_amount": round(deposit, 2),
        "amount_paid_total": round(paid, 2),
        "balance_amount": balance,
        "payment_status": status,
    }


def _normalize_order(order: dict) -> dict:
    """Aplica defaults a órdenes legacy para no romper GET/PUT (T9)."""
    o = dict(order)
    defaults = {
        "client_id": "",
        "variant_id": "",
        "variant_name": "",
        "quantity": 1,
        "size": "M",
        "custom_notes": "",
        "notes": "",
        "quoted_price": 0,
        "due_date": "",
        "status": "pendiente",
        "deposit_amount": 0,
        "deposit_date": None,
        "amount_paid_total": 0,
        "payment_status": "sin_pago",
        "materials_cost_snapshot": None,
        "labor_cost_snapshot": None,
        "retail_price_snapshot": None,
        "stock_deducted": False,
        "production_id": None,
        "contact_phone": "",
        "whatsapp_ready_sent_at": None,
        "tracking_number": "",
        "shipping_agency": "",
    }
    for key, value in defaults.items():
        if key not in o:
            o[key] = value

    # Campos numéricos / bool que no deben quedar en None
    if o.get("quantity") is None or int(o.get("quantity") or 0) < 1:
        o["quantity"] = 1
    else:
        o["quantity"] = int(o["quantity"])
    for num_key in ("quoted_price", "deposit_amount", "amount_paid_total"):
        if o.get(num_key) is None:
            o[num_key] = 0

    # notes ↔ custom_notes
    if not o.get("notes") and o.get("custom_notes"):
        o["notes"] = o["custom_notes"]
    if not o.get("custom_notes") and o.get("notes"):
        o["custom_notes"] = o["notes"]

    pay = _compute_payment_fields(
        o.get("quoted_price", 0),
        o.get("deposit_amount", 0),
        o.get("amount_paid_total", 0),
    )
    # Montos son la fuente de verdad del estado de pago
    o["balance_amount"] = pay["balance_amount"]
    o["payment_status"] = pay["payment_status"]
    o["amount_paid_total"] = pay["amount_paid_total"]
    o["deposit_amount"] = pay["deposit_amount"]

    if o.get("status") not in VALID_ORDER_STATUSES:
        o["status"] = "pendiente"

    o["stock_deducted"] = bool(o.get("stock_deducted", False))
    return o


def _order_from_create(order: OrderCreate, existing: Optional[dict] = None) -> dict:
    """Construye un dict de orden listo para persistir a partir del modelo de entrada."""
    data = order.model_dump()
    # Fusionar notas
    notes = (data.get("notes") or data.get("custom_notes") or "").strip()
    data["notes"] = notes
    data["custom_notes"] = notes

    pay = _compute_payment_fields(
        data.get("quoted_price", 0),
        data.get("deposit_amount", 0),
        data.get("amount_paid_total", 0),
    )
    data.update(pay)

    if data.get("retail_price_snapshot") is None and data.get("quoted_price"):
        data["retail_price_snapshot"] = data["quoted_price"]

    # deposit_date automático si hay adelanto y no se envió fecha
    if data.get("deposit_amount", 0) > 0 and not data.get("deposit_date"):
        data["deposit_date"] = datetime.now().date().isoformat()

    if data.get("payment_status") == "seña":
        data["payment_status"] = "adelanto"
    if data.get("payment_status") not in ("sin_pago", "adelanto", "pagado"):
        data["payment_status"] = "sin_pago"
    if data.get("status") not in VALID_ORDER_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Estado no válido. Opciones: {', '.join(sorted(VALID_ORDER_STATUSES))}",
        )

    # Preservar flags de orquestación si se actualiza una orden existente
    if existing:
        data["stock_deducted"] = bool(existing.get("stock_deducted", False))
        # No borrar production_id / whatsapp al editar campos de ficha
        if not data.get("production_id"):
            data["production_id"] = existing.get("production_id")
        if not data.get("whatsapp_ready_sent_at"):
            data["whatsapp_ready_sent_at"] = existing.get("whatsapp_ready_sent_at")
        # Permitir subir adelanto sin resetear stock_deducted
        data["stock_deducted"] = bool(existing.get("stock_deducted", False))

    return data


def _load_orders() -> List[dict]:
    orders_path = _data_file("orders_data.json")
    if not os.path.exists(orders_path):
        return []
    try:
        with open(orders_path, "r", encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, list):
            return []
        return [_normalize_order(o) for o in raw]
    except (json.JSONDecodeError, IOError):
        return []


def _save_orders(orders: List[dict]):
    # Persistir sin campos puramente calculados duplicados está ok;
    # balance_amount se puede recalcular al leer.
    to_save = []
    for o in orders:
        row = dict(o)
        row.pop("balance_amount", None)  # se recalcula en _normalize_order
        to_save.append(row)
    with open(_data_file("orders_data.json"), "w", encoding="utf-8") as f:
        json.dump(to_save, f, ensure_ascii=False, indent=2)


# --- BACKUP / RESTORE ---

@app.get("/api/backup")
def backup_all_data():
    """Exporta un backup consolidado de todos los datos del taller."""
    return {
        "products": _load_products(),
        "clients": _load_clients(),
        "production": _load_production(),
        "inventory": _load_inventory(),
        "suppliers": _load_suppliers(),
        "orders": _load_orders(),
        "inventory_movements": _load_movements(),
        "transactions": _load_transactions()
    }


@app.post("/api/restore")
def restore_all_data(data: dict):
    """Restaura todos los datos del taller desde un backup consolidado."""
    if "products" in data:
        _save_products(data["products"])
    if "clients" in data:
        _save_clients(data["clients"])
    if "production" in data:
        _save_production(data["production"])
    if "inventory" in data:
        _save_inventory(data["inventory"])
    if "suppliers" in data:
        _save_suppliers(data["suppliers"])
    if "orders" in data:
        _save_orders(data["orders"])
    if "inventory_movements" in data:
        _save_movements(data["inventory_movements"])
    if "transactions" in data:
        _save_transactions(data["transactions"])
    return {"restored": True}



# --- ENDPOINTS DE INVENTARIO ---

@app.get("/api/inventory/alerts")
def get_inventory_alerts():
    """Retorna solo los items con stock por debajo del mínimo."""
    items = _load_inventory()
    alerts = []
    for item in items:
        if item["stock"] <= item["min_stock"]:
            alerts.append({**item, "alert": True})
    return alerts


@app.get("/api/inventory")
def get_inventory():
    """Retorna el inventario completo con indicador de alerta."""
    items = _load_inventory()
    result = []
    for item in items:
        result.append({**item, "alert": item["stock"] <= item["min_stock"]})
    return result


@app.put("/api/inventory/{item_key}")
def update_inventory(item_key: str, update: InventoryUpdate):
    """Actualiza el stock de un item sumando/restando la cantidad indicada."""
    items = _load_inventory()
    for i, item in enumerate(items):
        if item["item_key"] == item_key:
            new_stock = round(item["stock"] + update.quantity, 2)
            if new_stock < 0:
                raise HTTPException(
                    status_code=400,
                    detail=f"Stock insuficiente. Stock actual: {item['stock']}, movimiento solicitado: {update.quantity}"
                )
            items[i]["stock"] = new_stock
            _save_inventory(items)
            # Log movement
            reason = update.reason or ("entrada" if update.quantity >= 0 else "merma")
            ref = "Ajuste manual de stock"
            if reason == "compra":
                ref = "Compra de insumos"
            elif reason == "donacion":
                ref = "Donación recibida"
            elif reason == "merma":
                ref = "Merma / Desperdicio"
            _log_movement(item_key, update.quantity, reason, ref)
            return {**items[i], "alert": items[i]["stock"] <= items[i]["min_stock"], "movement": update.quantity, "reason": update.reason}
    raise HTTPException(status_code=404, detail=f"Item '{item_key}' no encontrado en el inventario.")


@app.get("/api/inventory/movements")
def get_inventory_movements():
    """Retorna el historial de movimientos del inventario."""
    movements = _load_movements()
    movements.sort(key=lambda x: x.get("date", ""), reverse=True)
    return movements


@app.get("/api/inventory/supplier-order-list")
def get_supplier_order_list():
    """Calcula la lista consolidada de insumos a pedir a proveedores según las órdenes activas."""
    orders = [o for o in _load_orders() if o.get("status") in ("pendiente", "en_confeccion")]
    needed_totals: Dict[str, float] = {}

    for order in orders:
        product_key = order.get("product_key")
        qty = int(order.get("quantity") or 1)
        bom = DEFAULT_BOMS.get(product_key)
        if not bom:
            continue
        order_needed = {
            "argollas": bom.argollas * qty,
            "hebillas": bom.hebillas * qty,
            "remaches": bom.remaches * qty,
            "ojalillos": bom.ojalillos * qty,
            "varillas": bom.varillas * qty,
            "cadenas": bom.cadenas * qty,
            "tachas": bom.tachas * qty,
            "mosquetones": bom.mosquetones * qty,
            "cinta": bom.cinta * qty,
        }
        for k, v in order_needed.items():
            if v > 0:
                needed_totals[k] = needed_totals.get(k, 0.0) + v

    inventory = {i["item_key"]: i for i in _load_inventory()}
    missing_items = []
    text_lines = ["📦 *PEDIDO DE INSUMOS - TORMENTA INDUMENTARIA*", "━━━━━━━━━━━━━━━━━━━━━━━"]

    for key, total_needed in needed_totals.items():
        inv_item = inventory.get(key, {"name": key, "stock": 0.0, "unit": "uds"})
        current_stock = float(inv_item.get("stock", 0.0))
        shortage = round(max(0.0, total_needed - current_stock), 2)
        if shortage > 0:
            missing_items.append({
                "item_key": key,
                "name": inv_item.get("name", key),
                "total_needed": total_needed,
                "current_stock": current_stock,
                "shortage": shortage,
                "unit": inv_item.get("unit", "uds")
            })
            text_lines.append(f"• {inv_item.get('name', key)}: {shortage} {inv_item.get('unit', 'uds')}")

    if not missing_items:
        text_message = "✅ ¡Stock suficiente! No hay insumos faltantes para las órdenes activas del taller."
    else:
        text_lines.append("━━━━━━━━━━━━━━━━━━━━━━━")
        text_lines.append("📌 Favor confirmar disponibilidad y tiempos de despacho.")
        text_message = "\n".join(text_lines)

    return {
        "active_orders_count": len(orders),
        "missing_items": missing_items,
        "text_message": text_message
    }



# --- ENDPOINTS DE PROVEEDORES ---

@app.get("/api/suppliers/compare")
def compare_suppliers():
    """Compara precios de todos los proveedores por item, ordenados de menor a mayor precio."""
    suppliers = _load_suppliers()
    comparison: Dict[str, list] = {}
    for sup in suppliers:
        for item_key, price in sup.get("prices", {}).items():
            if item_key not in comparison:
                comparison[item_key] = []
            comparison[item_key].append({"supplier": sup["name"], "price": price})
    # Ordenar cada lista por precio ascendente
    for item_key in comparison:
        comparison[item_key].sort(key=lambda x: x["price"])
    return comparison


@app.get("/api/suppliers")
def list_suppliers():
    """Lista todos los proveedores registrados."""
    return _load_suppliers()


@app.post("/api/suppliers", status_code=201)
def create_supplier(supplier: SupplierCreate):
    """Registra un nuevo proveedor."""
    suppliers = _load_suppliers()
    now = datetime.now().isoformat()
    new_supplier = {
        "id": str(uuid.uuid4())[:8],
        **supplier.model_dump(),
        "created_at": now
    }
    suppliers.append(new_supplier)
    _save_suppliers(suppliers)
    return new_supplier


@app.put("/api/suppliers/{supplier_id}")
def update_supplier(supplier_id: str, supplier: SupplierCreate):
    """Actualiza los datos de un proveedor existente."""
    suppliers = _load_suppliers()
    for i, s in enumerate(suppliers):
        if s["id"] == supplier_id:
            suppliers[i] = {
                **s,
                **supplier.model_dump(),
            }
            _save_suppliers(suppliers)
            return suppliers[i]
    raise HTTPException(status_code=404, detail="Proveedor no encontrado.")


@app.delete("/api/suppliers/{supplier_id}")
def delete_supplier(supplier_id: str):
    """Elimina un proveedor por su ID."""
    suppliers = _load_suppliers()
    original_len = len(suppliers)
    suppliers = [s for s in suppliers if s["id"] != supplier_id]
    if len(suppliers) == original_len:
        raise HTTPException(status_code=404, detail="Proveedor no encontrado.")
    _save_suppliers(suppliers)
    return {"deleted": True, "id": supplier_id}


# --- ENDPOINTS DE FINANZAS & CASHFLOW ---

@app.get("/api/finances/transactions")
def list_transactions():
    """Lista todas las transacciones financieras (ingresos y egresos)."""
    return _load_transactions()

@app.post("/api/finances/transactions", status_code=201)
def create_transaction(tx: TransactionCreate):
    """Registra una nueva transacción financiera."""
    txs = _load_transactions()
    now_str = datetime.now().isoformat()
    new_tx = {
        "id": f"tx_{uuid.uuid4().hex[:8]}",
        **tx.model_dump(),
        "date": tx.date or now_str
    }
    txs.insert(0, new_tx)
    _save_transactions(txs)
    return new_tx

@app.get("/api/finances/summary")
def get_finances_summary():
    """Obtiene un resumen consolidado del estado financiero del taller."""
    txs = _load_transactions()
    orders = _load_orders()

    total_income = sum(float(t.get("amount", 0)) for t in txs if t.get("type") == "ingreso")
    total_expense = sum(float(t.get("amount", 0)) for t in txs if t.get("type") == "egreso")
    net_balance = round(total_income - total_expense, 2)

    pending_receivables = 0.0
    for o in orders:
        if o.get("status") not in ["entregado", "cancelado"]:
            price = float(o.get("quoted_price", 0))
            paid = float(o.get("amount_paid_total") or o.get("deposit_amount") or 0)
            pending_receivables += max(0.0, price - paid)

    return {
        "total_income": round(total_income, 2),
        "total_expense": round(total_expense, 2),
        "net_balance": net_balance,
        "pending_receivables": round(pending_receivables, 2),
        "transactions_count": len(txs)
    }


# --- ENDPOINTS DE PEDIDOS / ÓRDENES DE PRODUCCIÓN ---

@app.get("/api/orders")
def list_orders(status: Optional[str] = None):
    """Lista todos los pedidos. Filtro opcional por estado (?status=pendiente)."""
    orders = _load_orders()
    if status:
        if status not in VALID_ORDER_STATUSES:
            raise HTTPException(
                status_code=400,
                detail=f"Estado no válido. Opciones: {', '.join(sorted(VALID_ORDER_STATUSES))}",
            )
        orders = [o for o in orders if o.get("status") == status]
    return orders


@app.post("/api/orders", status_code=201)
def create_order(order: OrderCreate):
    """Crea un nuevo pedido de producción (campos de adelanto/stock con defaults suaves)."""
    if order.status not in VALID_ORDER_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Estado no válido. Opciones: {', '.join(sorted(VALID_ORDER_STATUSES))}",
        )
    orders = _load_orders()
    now = datetime.now().isoformat()
    body = _order_from_create(order)
    # Alta: nunca nace con stock ya descontado
    body["stock_deducted"] = False
    body["production_id"] = None
    new_order = _normalize_order({
        "id": str(uuid.uuid4())[:8],
        **body,
        "created_at": now,
        "updated_at": now,
    })
    orders.append(new_order)
    _save_orders(orders)
    return new_order


@app.post("/api/orders/from-quote", status_code=201)
def create_order_from_quote(body: OrderFromQuoteCreate):
    """Crea una orden en estado pendiente a partir de los datos de una cotización (D4)."""
    client_name = (body.client_name or "").strip()
    contact_phone = (body.contact_phone or "").strip()
    if body.client_id:
        for c in _load_clients():
            if c.get("id") == body.client_id:
                if not client_name:
                    client_name = c.get("name", "")
                if not contact_phone:
                    cand = (c.get("phone") or c.get("contact") or "").strip()
                    if sum(ch.isdigit() for ch in cand) >= 6:
                        contact_phone = cand
                break
    if not client_name:
        client_name = "Cliente"

    products = _load_products()
    prod = products.get(body.product_key, {}) if isinstance(products, dict) else {}
    product_name = (body.product_name or "").strip() or prod.get("name") or body.product_key
    variant_name = (body.variant_name or "").strip()
    if body.variant_id and not variant_name and isinstance(prod.get("variants"), list):
        for v in prod["variants"]:
            if v.get("id") == body.variant_id:
                variant_name = v.get("name", "")
                break

    retail_snap = body.retail_price_snapshot if body.retail_price_snapshot is not None else body.quoted_price
    order_model = OrderCreate(
        client_id=body.client_id or "",
        client_name=client_name,
        product_key=body.product_key,
        product_name=product_name,
        variant_id=body.variant_id or "",
        variant_name=variant_name,
        quantity=body.quantity,
        size=body.size or "M",
        custom_notes=body.custom_notes or body.notes or "",
        notes=body.notes or body.custom_notes or "",
        quoted_price=body.quoted_price,
        due_date=body.due_date or "",
        status="pendiente",
        deposit_amount=body.deposit_amount,
        materials_cost_snapshot=body.materials_cost_snapshot,
        labor_cost_snapshot=body.labor_cost_snapshot,
        retail_price_snapshot=retail_snap,
        contact_phone=contact_phone,
    )
    return create_order(order_model)


@app.get("/api/orders/{order_id}/whatsapp-ready")
def get_order_whatsapp_ready(order_id: str):
    """Genera texto y link wa.me para avisar al cliente que su pedido está listo (D9)."""
    orders = _load_orders()
    order = next((o for o in orders if o["id"] == order_id), None)
    if not order:
        raise HTTPException(status_code=404, detail="Pedido no encontrado.")

    phone = (order.get("contact_phone") or "").strip()
    if not phone and order.get("client_id"):
        for c in _load_clients():
            if c.get("id") == order["client_id"]:
                cand = (c.get("phone") or c.get("contact") or "").strip()
                if sum(ch.isdigit() for ch in cand) >= 6:
                    phone = cand
                break

    digits = re.sub(r"\D", "", phone)
    client_name = order.get("client_name") or "hola"
    product_name = order.get("product_name") or order.get("product_key") or "Prenda"
    variant_name = (order.get("variant_name") or "").strip()
    variant_suffix = f" ({variant_name})" if variant_name and variant_name != "Standard / Base" else ""
    qty = int(order.get("quantity") or 1)
    size = order.get("size") or "M"
    quoted = float(order.get("quoted_price") or 0)
    balance = float(order.get("balance_amount") or 0)
    quoted_fmt = f"{int(round(quoted)):,}".replace(",", ".")
    balance_fmt = f"{int(round(balance)):,}".replace(",", ".")

    text = (
        f"Hola {client_name}! ⚡\n"
        f"Tu pedido de Tormenta Indumentaria ya está listo:\n"
        f"• {product_name}{variant_suffix} × {qty} (talle {size})\n"
        f"• Total: ${quoted_fmt}\n"
        f"• Saldo: ${balance_fmt}\n"
        f"Podemos coordinar entrega o retiro cuando quieras.\n"
        f"Gracias por elegir Tormenta Indumentaria 🖤"
    )
    url = f"https://wa.me/{digits}?text={urllib.parse.quote(text)}" if digits else None
    return {
        "order_id": order_id,
        "text": text,
        "url": url,
        "phone": digits,
    }


@app.put("/api/orders/{order_id}")
def update_order(order_id: str, order: OrderCreate):
    """Actualiza un pedido existente (preserva stock_deducted / production_id)."""
    if order.status not in VALID_ORDER_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Estado no válido. Opciones: {', '.join(sorted(VALID_ORDER_STATUSES))}",
        )
    orders = _load_orders()
    for i, o in enumerate(orders):
        if o["id"] == order_id:
            body = _order_from_create(order, existing=o)
            orders[i] = _normalize_order({
                **o,
                **body,
                "id": o["id"],
                "created_at": o.get("created_at", datetime.now().isoformat()),
                "updated_at": datetime.now().isoformat(),
            })
            _save_orders(orders)
            return orders[i]
    raise HTTPException(status_code=404, detail="Pedido no encontrado.")


@app.put("/api/orders/{order_id}/status")
def update_order_status(order_id: str, body: OrderStatusUpdate):
    """Actualiza el estado de un pedido con side-effects (D3).

    Al pasar a `terminado` (si aún no stock_deducted):
      1. Verifica stock del BOM × quantity
      2. Si falta → 400 y el estado NO cambia
      3. Si ok → deduct + movements + production record + stock_deducted=true
    Reentrada a terminado con stock_deducted ya true: no descuenta de nuevo (T6).
    Volver atrás desde terminado no reingresa stock (v1 documentado).
    """
    if body.status not in VALID_ORDER_STATUSES:
        raise HTTPException(
            status_code=400,
            detail=f"Estado no válido. Opciones: {', '.join(sorted(VALID_ORDER_STATUSES))}",
        )
    orders = _load_orders()
    for i, o in enumerate(orders):
        if o["id"] != order_id:
            continue

        order = dict(o)
        new_status = body.status

        # --- Orquestación al terminar ---
        if new_status == "terminado" and not order.get("stock_deducted"):
            product_key = order.get("product_key") or ""
            variant_id = order.get("variant_id") or None
            qty = int(order.get("quantity") or 1)
            product_name = order.get("product_name") or product_key or "prenda"
            reference = f"Orden {order_id}: confección de {qty}x {product_name}"

            if product_key and product_key != "custom":
                # deduct_bom lanza 400 si falta stock (estado intacto en disco)
                deduct_bom_for_product(
                    product_key=product_key,
                    quantity=qty,
                    reference=reference,
                    variant_id=variant_id,
                )

            prod = _create_production_from_order(order)
            order["production_id"] = prod["id"]
            order["stock_deducted"] = True

        order["status"] = new_status
        order["updated_at"] = datetime.now().isoformat()
        orders[i] = _normalize_order(order)
        _save_orders(orders)
        return orders[i]

    raise HTTPException(status_code=404, detail="Pedido no encontrado.")


@app.delete("/api/orders/{order_id}")
def delete_order(order_id: str):
    """Elimina un pedido por su ID."""
    orders = _load_orders()
    original_len = len(orders)
    orders = [o for o in orders if o["id"] != order_id]
    if len(orders) == original_len:
        raise HTTPException(status_code=404, detail="Pedido no encontrado.")
    _save_orders(orders)
    return {"deleted": True, "id": order_id}


# --- DASHBOARD / KPIs ---

@app.get("/api/dashboard")
def get_dashboard():
    """Retorna KPIs agregados: producción mensual, alertas, pedidos, tendencias semanales y mensuales."""
    production = _load_production()
    inventory = _load_inventory()
    orders = _load_orders()

    now = datetime.now()
    current_year = now.year
    current_month = now.month

    # --- Producción del mes actual ---
    total_units = 0
    total_revenue = 0.0
    total_cost = 0.0
    for rec in production:
        try:
            rec_date = datetime.fromisoformat(rec["date"])
            if rec_date.year == current_year and rec_date.month == current_month:
                total_units += rec.get("quantity", 0)
                total_revenue += rec.get("retail_price", 0) * rec.get("quantity", 0)
                total_cost += rec.get("materials_cost", 0) + rec.get("labor_cost", 0)
        except (ValueError, KeyError):
            continue

    net_profit = round(total_revenue - total_cost, 2)

    production_this_month = {
        "total_units": total_units,
        "total_revenue": round(total_revenue, 2),
        "total_cost": round(total_cost, 2),
        "net_profit": net_profit
    }

    # --- Alertas de inventario ---
    inventory_alerts = sum(1 for item in inventory if item["stock"] <= item["min_stock"])

    # --- Pedidos atrasados (vencidos y no entregados) ---
    today_str = now.strftime("%Y-%m-%d")
    overdue_orders = 0
    for o in orders:
        if o.get("status") != "entregado" and o.get("due_date") and o.get("due_date") < today_str:
            overdue_orders += 1

    # --- Pedidos por estado ---
    orders_by_status: Dict[str, int] = {"pendiente": 0, "en_confeccion": 0, "terminado": 0, "entregado": 0}
    for o in orders:
        st = o.get("status", "pendiente")
        if st in orders_by_status:
            orders_by_status[st] += 1
    pending_orders = orders_by_status["pendiente"]

    # --- Producción por semana (últimas 8 semanas) ---
    from collections import defaultdict
    weekly: Dict[str, dict] = defaultdict(lambda: {"units": 0, "revenue": 0.0})
    for rec in production:
        try:
            rec_date = datetime.fromisoformat(rec["date"])
            iso_cal = rec_date.isocalendar()
            week_key = f"{iso_cal[0]}-W{iso_cal[1]:02d}"
            qty = rec.get("quantity", 0)
            weekly[week_key]["units"] += qty
            weekly[week_key]["revenue"] += rec.get("retail_price", 0) * qty
        except (ValueError, KeyError):
            continue

    sorted_weeks = sorted(weekly.keys(), reverse=True)[:8]
    production_by_week = [
        {"week": w, "units": weekly[w]["units"], "revenue": round(weekly[w]["revenue"], 2)}
        for w in sorted_weeks
    ]

    # --- Desglose de costos del mes ---
    materials_cost_month = 0.0
    labor_cost_month = 0.0
    for rec in production:
        try:
            rec_date = datetime.fromisoformat(rec["date"])
            if rec_date.year == current_year and rec_date.month == current_month:
                materials_cost_month += rec.get("materials_cost", 0)
                labor_cost_month += rec.get("labor_cost", 0)
        except (ValueError, KeyError):
            continue

    cost_breakdown = {
        "materials": round(materials_cost_month, 2),
        "labor": round(labor_cost_month, 2)
    }

    # --- Tendencia de ganancia mensual (últimos 6 meses) ---
    monthly: Dict[str, dict] = defaultdict(lambda: {"revenue": 0.0, "cost": 0.0})
    for rec in production:
        try:
            rec_date = datetime.fromisoformat(rec["date"])
            month_key = f"{rec_date.year}-{rec_date.month:02d}"
            qty = rec.get("quantity", 0)
            monthly[month_key]["revenue"] += rec.get("retail_price", 0) * qty
            monthly[month_key]["cost"] += rec.get("materials_cost", 0) + rec.get("labor_cost", 0)
        except (ValueError, KeyError):
            continue

    sorted_months = sorted(monthly.keys(), reverse=True)[:6]
    monthly_profit_trend = [
        {"month": m, "profit": round(monthly[m]["revenue"] - monthly[m]["cost"], 2)}
        for m in sorted_months
    ]

    return {
        "production_this_month": production_this_month,
        "inventory_alerts": inventory_alerts,
        "pending_orders": pending_orders,
        "overdue_orders": overdue_orders,
        "orders_by_status": orders_by_status,
        "production_by_week": production_by_week,
        "cost_breakdown": cost_breakdown,
        "monthly_profit_trend": monthly_profit_trend
    }


# --- RUTAS DE INTERFAZ ESTATICA ---

@app.get("/")
def read_root():
    index_path = os.path.join(static_dir, "index.html")
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"message": "El Optimizador de Tormenta Indumentaria está activo. Por favor, crea el archivo static/index.html para ver la UI."}

# Servir archivos estáticos individuales desde la raíz para compatibilidad con Netlify/Jamstack
@app.get("/style.css")
def get_style():
    return FileResponse(os.path.join(static_dir, "style.css"))

@app.get("/app.js")
def get_app():
    return FileResponse(os.path.join(static_dir, "app.js"))

@app.get("/manifest.json")
def get_manifest():
    return FileResponse(os.path.join(static_dir, "manifest.json"), media_type="application/json")

@app.get("/sw.js")
def get_service_worker():
    return FileResponse(os.path.join(static_dir, "sw.js"), media_type="application/javascript", headers={"Service-Worker-Allowed": "/"})

@app.get("/icon-192.png")
def get_icon_192():
    return FileResponse(os.path.join(static_dir, "icon-192.png"), media_type="image/png")

@app.get("/icon-512.png")
def get_icon_512():
    return FileResponse(os.path.join(static_dir, "icon-512.png"), media_type="image/png")

# Registrar la carpeta estática para servir otros archivos (CSS, JS, imágenes)
app.mount("/static", StaticFiles(directory=static_dir), name="static")

if __name__ == "__main__":
    import uvicorn
    # Ejecutar en el puerto 8000
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
