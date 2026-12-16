#!/usr/bin/env python3
"""CDK app: QuantiaDemoBackend (API, decision, events, cases, audit) + QuantiaDemoConsole (CloudFront).

Deploy:  npx aws-cdk@latest deploy --all --profile insbuilt-dev
Destroy: npx aws-cdk@latest destroy --all --profile insbuilt-dev
"""

import os
import shutil
import sys
from pathlib import Path

import aws_cdk as cdk

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parent
sys.path.insert(0, str(BACKEND / "core"))
sys.path.insert(0, str(HERE))

from stacks import BackendStack, ConsoleStack  # noqa: E402


def build_lambda_asset() -> Path:
    """Copy the pure-Python core and the handlers into one asset dir (no Docker, no third-party deps)."""
    out = HERE / ".build" / "lambda"
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    shutil.copytree(BACKEND / "core" / "quantia_core", out / "quantia_core",
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for f in (BACKEND / "lambdas").glob("*.py"):
        shutil.copy(f, out / f.name)
    return out


app = cdk.App()
env = cdk.Environment(account=os.environ.get("CDK_DEFAULT_ACCOUNT"), region=os.environ.get("CDK_DEFAULT_REGION", "us-east-1"))
backend = BackendStack(app, "QuantiaDemoBackend", asset_dir=str(build_lambda_asset()), env=env,
                       description="Quantia fraud prevention demo backend (synthetic data)")
ConsoleStack(app, "QuantiaDemoConsole", frontend_dir=str(BACKEND.parent / "frontend"),
             api_base=backend.api_base, ws_url=backend.ws_url, env=env,
             description="Quantia fraud prevention demo console (CloudFront)")
cdk.Tags.of(app).add("Project", "quantia-demo")
app.synth()
