from typing import Dict,  Any
import ast
import math
import operator
from .tool import Tool
from . import prompts

from app.common import get_logger, MessageQueue
logger = get_logger()

MAX_EXPRESSION_LENGTH = 200
MAX_EXPONENT = 1000

BINARY_OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow,
}
UNARY_OPERATORS = {ast.UAdd: operator.pos, ast.USub: operator.neg}
FUNCTIONS = {
    "sqrt": math.sqrt, "cbrt": lambda x: math.copysign(abs(x) ** (1 / 3), x), "abs": abs, "round": round,
    "min": min, "max": max, "floor": math.floor, "ceil": math.ceil,
    "exp": math.exp, "ln": math.log, "log": math.log, "log10": math.log10, "log2": math.log2,
    "sin": math.sin, "cos": math.cos, "tan": math.tan, "asin": math.asin, "acos": math.acos, "atan": math.atan,
    "radians": math.radians, "degrees": math.degrees, "factorial": lambda n: math.factorial(int(n)) if 0 <= n <= 100 else math.nan,
}
CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


class CalculationError(Exception):
    pass


def _evaluate(node):
    if isinstance(node, ast.Expression):
        return _evaluate(node.body)
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.Name) and node.id in CONSTANTS:
        return CONSTANTS[node.id]
    if isinstance(node, ast.BinOp) and type(node.op) in BINARY_OPERATORS:
        left, right = _evaluate(node.left), _evaluate(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > MAX_EXPONENT:
            raise CalculationError(f"exponent too large (max {MAX_EXPONENT})")
        return BINARY_OPERATORS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in UNARY_OPERATORS:
        return UNARY_OPERATORS[type(node.op)](_evaluate(node.operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in FUNCTIONS and not node.keywords:
        return FUNCTIONS[node.func.id](*[_evaluate(arg) for arg in node.args])
    raise CalculationError(f"unsupported element '{ast.unparse(node) if hasattr(ast, 'unparse') else type(node).__name__}'")


def calculate(expression: str) -> str:
    """returns the formatted result, raises CalculationError for user facing problems"""
    expression = str(expression).strip()
    if not expression or len(expression) > MAX_EXPRESSION_LENGTH:
        raise CalculationError(f"expression empty or longer than {MAX_EXPRESSION_LENGTH} characters")
    # people (and LLMs) write ^ for power, × and ÷ for multiply and divide
    normalized = expression.replace("^", "**").replace("×", "*").replace("÷", "/")
    try:
        tree = ast.parse(normalized, mode="eval")
    except SyntaxError:
        raise CalculationError(f"invalid expression '{expression}'")
    try:
        value = _evaluate(tree)
    except ZeroDivisionError:
        raise CalculationError("division by zero")
    except (ValueError, OverflowError, TypeError) as e:
        raise CalculationError(f"math error: {e}")

    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        raise CalculationError("result is not a finite number")
    if isinstance(value, float) and value.is_integer() and abs(value) < 1e15:
        value = int(value)
    return f"{value:.12g}" if isinstance(value, float) else str(value)


class CalculatorTool(Tool):
    description = prompts.CALCULATOR_DESCRIPTION
    # #256 tune tries (dataset of 460 rows): 0. baseline (0.75, 0.9): fp 0+1 weak 11 miss 3 ok 10/24
    # 1. thresholds (0.75, 0.8), the recommended pair: fp 1+0 weak 4 miss 3 ok 17/24 (kept)
    # 2. 1 plus question_not "program code to run or to explain": fp 0+0 weak 4 miss 7 ok 13/24 (capped real sums, reverted)
    # 3. 1 plus question "square root or a power of a number": fp 3+0 weak 4 miss 1 ok 19/24 (forced code rows, replaced by 5)
    # 4. 3 as a choice, B "code to run, or no root or power": fp 2+1 weak 4 miss 1 ok 19/24 (replaced by 5)
    # 5. 3 as a noul with criteria: fp 1+0 weak 4 miss 1 ok 19/24 (kept)
    thresholds = (0.75, 0.8)    # (recommended, mandatory), #254: from recommended offered, from mandatory called
    detection = "laya"    # "laya", "both" or "llm" (Tool.detection), #256: first pass, tuned by hand
    question_llm = []    # criteria for the llm classifier (Tool.question_llm), empty: its question
    question = [
        {"choice": "Does the user ask you to work out a calculation with numbers?",
         "criteria": {"A": "yes, an arithmetic or math problem with numbers to solve", "B": "no, e.g. code to run, or numbers without a calculation"}},
        "Does the user ask you to split a bill or an amount between people?",
        "Does the user ask for the sine, cosine or tangent of an angle?",
        {"noul": "Does the user ask for the square root or a power of a number?",
         "criteria": {"true": "a square root or a power of a number to work out", "false": "no square root or power to work out"}},
        {"noul": "Does the user ask you to calculate savings, a loan payment or a split bill?",
         "criteria": {"true": "savings, a loan payment or a bill to split", "false": "not savings, a loan payment or a bill to split"}},
    ]

    def __init__(self, db, infrastructure, user_id: int, contact_id: int, conversation_id: int, tool_call: Dict[str, Any]):
        super().__init__(db, infrastructure, user_id, contact_id, conversation_id, tool_call)

    @classmethod
    def name(cls) -> str:
        return "calculate"

    def execute(self) -> None:
        if not "expression" in self.tool_call:
            logger.error("invalid calculate")
            return None

        expression = self.tool_call["expression"]
        MessageQueue().send_status_message("calculating")

        try:
            result = {"tool": self.name(), "text": f"{expression} = {calculate(expression)}"}
        except CalculationError as e:
            logger.warning(f"calculate {expression} failed: {e}")
            result = {"tool": self.name(), "error": str(e)}
        except Exception as e:
            logger.error(f"failed to calculate {repr(e)}")
            result = {"tool": self.name(), "error": "calculation failed"}

        self.add_result(result)

    @classmethod
    def prompt(cls) -> str:
        return prompts.CALCULATOR_PROMPT
