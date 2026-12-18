"""Decimal calculations. No user expression is executed as Python."""
import ast
import operator
import re
from decimal import Decimal, DecimalException, ROUND_HALF_UP, ROUND_CEILING, ROUND_FLOOR

from .domain import integer_money, prorate

FEES = {"architectural":"Architectural design","interior":"Interior design","administration":"Administration",
        "operations":"Operating costs","site":"Site services","management":"Management fees"}
OPS = {ast.Add:operator.add,ast.Sub:operator.sub,ast.Mult:operator.mul,ast.Div:operator.truediv}

def quantity(formula, values):
    if not formula.strip():
        return ""
    if len(formula)>500:
        raise ValueError("Shorten the formula to 500 characters.")
    refs = {}
    def ref(match):
        name = match.group(1).strip()
        var = "_p"+str(len(refs))
        if name not in values:
            raise ValueError(f"Unknown measurement [{name}].")
        refs[var] = values[name]
        return var
    expr = re.sub(r"\[([^\[\]]+)\]",ref,formula.strip().removeprefix("=").strip())
    def visit(n):
        if isinstance(n,ast.Name) and n.id in refs:
            if refs[n.id]=="":
                return None
            return Decimal(refs[n.id])
        if isinstance(n,ast.Constant) and type(n.value) in (int,float):
            return Decimal(ast.get_source_segment(expr,n))
        if isinstance(n,ast.UnaryOp) and isinstance(n.op,(ast.USub,ast.UAdd)):
            num = visit(n.operand)
            return None if num is None else (-num if isinstance(n.op,ast.USub) else num)
        if isinstance(n,ast.BinOp) and type(n.op) in OPS:
            a,b=visit(n.left),visit(n.right)
            return None if None in (a,b) else OPS[type(n.op)](a,b)
        if isinstance(n,ast.Call) and isinstance(n.func,ast.Name) and not n.keywords:
            args=[visit(arg) for arg in n.args]
            fn=n.func.id.lower()
            if fn in ("max","min") and args:
                return None if None in args else (max if fn=="max" else min)(args)
            modes={"ceil":ROUND_CEILING,"floor":ROUND_FLOOR,"round":ROUND_HALF_UP}
            if fn in modes and len(args)==1:
                return None if args[0] is None else args[0].to_integral_value(rounding=modes[fn])
        raise ValueError("Use measurements in brackets, arithmetic, ceil, floor, round, min or max.")
    try:
        tree=ast.parse(expr,mode="eval")
        if sum(1 for _ in ast.walk(tree))>150:
            raise ValueError("Split this calculation into smaller formulas.")
        value=visit(tree.body)
        if value is None:
            return ""
        if not value.is_finite() or not 0<=value<=1000000:
            raise ValueError("Quantity must be between 0 and 1,000,000.")
        return format(value.quantize(Decimal(".0001"),rounding=ROUND_HALF_UP).normalize(),"f")
    except (SyntaxError,DecimalException,RecursionError,OverflowError):
        raise ValueError("Invalid arithmetic. Check the formula and divisors.")

def material_allowance(line):
    """Always rebuild from the raw rate. The original budget snapshots this total."""
    if not str(line.get("catalog_id") or "").startswith(("pc:", "mi:")):
        return 0
    raw = int((Decimal(line.get("quantity") or 0) * (line.get("price") or 0))
              .quantize(Decimal(1), rounding=ROUND_HALF_UP))
    extra = prorate(raw, 500)
    line.update(contingency=extra, total=raw+extra)
    return extra


def calculate(data):
    data["material_contingency"] = sum(material_allowance(line) for line in data["lines"])
    base=sum(line["total"] for line in data["lines"])
    rate=data.get("rate",0)
    if data.get("pricing")=="Margin":
        if rate>=10000:
            raise ValueError("Margin must be below 100%.")
        sell=int((Decimal(base)*10000/(10000-rate)).quantize(Decimal(1),rounding=ROUND_HALF_UP))
    else:
        sell=base+prorate(base,rate)
    fees={}
    for key in FEES:
        fees[key]=prorate(sell if key in data.get("compound",[]) else base,data.get(key,0))
        sell+=fees[key]
    data.update(cost=base,sell=sell,fee_amounts=fees)

def price_line(line, expr, price, values):
    qty=quantity(expr,values)
    cents=integer_money(price) if price.strip() else None
    if Decimal(qty or 0) and cents is None:
        raise ValueError("A nonzero quantity requires a unit cost.")
    line.update(formula=expr if expr.startswith("=") or "[" in expr or any(c in expr for c in "+*/()-") else "",
                quantity=qty,price=cents,total=int((Decimal(qty or 0)*(cents or 0)).quantize(Decimal(1),rounding=ROUND_HALF_UP)))
