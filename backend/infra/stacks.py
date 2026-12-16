import json

import aws_cdk as cdk
from aws_cdk import (
    Duration,
    RemovalPolicy,
    aws_apigatewayv2 as apigw,
    aws_apigatewayv2_integrations as integ,
    aws_appconfig as appconfig,
    aws_cloudfront as cf,
    aws_cloudfront_origins as origins,
    aws_dynamodb as ddb,
    aws_events as events,
    aws_events_targets as targets,
    aws_iam as iam,
    aws_kinesisfirehose as firehose,
    aws_lambda as lambda_,
    aws_logs as logs,
    aws_s3 as s3,
    aws_s3_deployment as s3deploy,
    aws_stepfunctions as sfn,
    aws_stepfunctions_tasks as tasks,
)
from constructs import Construct

from quantia_core import config as qcfg

PREFIX = "QuantiaDemo"
BEDROCK_PROFILE = "us.anthropic.claude-haiku-5-5"


class BackendStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, asset_dir: str, **kw):
        super().__init__(scope, cid, **kw)
        region, account = self.region, self.account

        # ---------- data ----------
        table = ddb.TableV2(
            self, "Table",
            partition_key=ddb.Attribute(name="pk", type=ddb.AttributeType.STRING),
            sort_key=ddb.Attribute(name="sk", type=ddb.AttributeType.STRING),
            billing=ddb.Billing.on_demand(),
            time_to_live_attribute="ttl",
            removal_policy=RemovalPolicy.DESTROY,
            global_secondary_indexes=[
                ddb.GlobalSecondaryIndexPropsV2(index_name="gsi1",
                                                partition_key=ddb.Attribute(name="gsi1pk", type=ddb.AttributeType.STRING),
                                                sort_key=ddb.Attribute(name="gsi1sk", type=ddb.AttributeType.STRING)),
                ddb.GlobalSecondaryIndexPropsV2(index_name="gsi2",
                                                partition_key=ddb.Attribute(name="gsi2pk", type=ddb.AttributeType.STRING),
                                                sort_key=ddb.Attribute(name="gsi2sk", type=ddb.AttributeType.STRING)),
            ],
        )
        bus = events.EventBus(self, "Bus", event_bus_name=f"{PREFIX}-bus")

        # ---------- configuration (AppConfig, zero-bake all at once) ----------
        ac_app = appconfig.Application(self, "ConfigApp", application_name=f"{PREFIX}-console")
        ac_env = appconfig.Environment(self, "ConfigEnv", application=ac_app, environment_name="demo",
                                       deletion_protection_check=appconfig.DeletionProtectionCheck.BYPASS)
        strategy = appconfig.DeploymentStrategy(
            self, "ZeroBake", deployment_strategy_name=f"{PREFIX}-zero-bake",
            rollout_strategy=appconfig.RolloutStrategy.linear(growth_factor=100, deployment_duration=Duration.minutes(0),
                                                              final_bake_time=Duration.minutes(0)))
        hosted = appconfig.HostedConfiguration(
            self, "Rules", application=ac_app, name="rules-policy-modules",
            content=appconfig.ConfigurationContent.from_inline_json(json.dumps(qcfg.default_config(), ensure_ascii=False)),
            deployment_strategy=strategy, deploy_to=[ac_env],
            deletion_protection_check=appconfig.DeletionProtectionCheck.BYPASS)

        # ---------- functions ----------
        code = lambda_.Code.from_asset(asset_dir)
        common_env = {
            "TABLE_NAME": table.table_name,
            "EVENT_BUS_NAME": bus.event_bus_name,
            "APPCONFIG_APP_ID": ac_app.application_id,
            "APPCONFIG_ENV_ID": ac_env.environment_id,
            "APPCONFIG_PROFILE_ID": hosted.configuration_profile_id,
            "APPCONFIG_STRATEGY_ID": strategy.deployment_strategy_id,
            "CONFIG_CACHE_S": "5",
        }

        def fn(name, handler, *, memory=512, timeout=10, extra_env=None):
            f = lambda_.Function(
                self, name, function_name=f"{PREFIX}-{name}", runtime=lambda_.Runtime.PYTHON_3_13,
                architecture=lambda_.Architecture.ARM_64, code=code, handler=handler, memory_size=memory,
                timeout=Duration.seconds(timeout), environment={**common_env, **(extra_env or {})},
                log_group=logs.LogGroup(self, f"{name}Logs", log_group_name=f"/aws/lambda/{PREFIX}-{name}",
                                        retention=logs.RetentionDays.ONE_WEEK, removal_policy=RemovalPolicy.DESTROY),
            )
            table.grant_read_write_data(f)
            bus.grant_put_events_to(f)
            return f

        def fn_arn(name):
            return f"arn:aws:lambda:{region}:{account}:function:{PREFIX}-{name}"

        decision = fn("decision", "decision_handler.handler", memory=1024)
        admin_env = {"DECISION_FUNCTION_NAME": f"{PREFIX}-decision", "SIM_FUNCTION_NAME": f"{PREFIX}-sim"}
        admin = fn("admin", "admin_handler.handler", memory=1024, timeout=29, extra_env=admin_env)
        sim = fn("sim", "sim_handler.handler", memory=512, timeout=120, extra_env=admin_env)
        invoke = iam.PolicyStatement(actions=["lambda:InvokeFunction"], resources=[fn_arn("decision"), fn_arn("sim")])
        for f in (admin, sim):
            f.add_to_role_policy(invoke)

        ac_base = f"arn:aws:appconfig:{region}:{account}:application/{ac_app.application_id}"
        read_cfg = iam.PolicyStatement(actions=["appconfig:StartConfigurationSession", "appconfig:GetLatestConfiguration"],
                                       resources=[f"{ac_base}/*"])
        for f in (decision, admin, sim):
            f.add_to_role_policy(read_cfg)
        admin.add_to_role_policy(iam.PolicyStatement(
            actions=["appconfig:CreateHostedConfigurationVersion", "appconfig:StartDeployment", "appconfig:GetDeployment",
                     "appconfig:ListDeployments", "appconfig:StopDeployment"],
            resources=[ac_base, f"{ac_base}/*",
                       f"arn:aws:appconfig:{region}:{account}:deploymentstrategy/{strategy.deployment_strategy_id}"]))

        # ---------- HTTP API (public, throttled; CORS for the console) ----------
        http = apigw.HttpApi(
            self, "Http", api_name=f"{PREFIX}-api", create_default_stage=False,
            cors_preflight=apigw.CorsPreflightOptions(
                allow_origins=["*"], allow_headers=["content-type"],
                allow_methods=[apigw.CorsHttpMethod.ANY], max_age=Duration.hours(1)))
        apigw.HttpStage(self, "HttpStage", http_api=http, stage_name="$default", auto_deploy=True,
                        throttle=apigw.ThrottleSettings(rate_limit=50, burst_limit=100))
        http.add_routes(path="/v1/decisions", methods=[apigw.HttpMethod.POST],
                        integration=integ.HttpLambdaIntegration("DecisionInt", decision))
        admin_int = integ.HttpLambdaIntegration("AdminInt", admin)
        for m in (apigw.HttpMethod.GET, apigw.HttpMethod.POST, apigw.HttpMethod.PUT, apigw.HttpMethod.DELETE):
            http.add_routes(path="/v1/{proxy+}", methods=[m], integration=admin_int)

        # ---------- WebSocket API ----------
        ws_conn = fn("ws", "ws_handler.connection", memory=256)
        ws_int = integ.WebSocketLambdaIntegration
        ws = apigw.WebSocketApi(
            self, "Ws", api_name=f"{PREFIX}-ws",
            connect_route_options=apigw.WebSocketRouteOptions(integration=ws_int("WsConnect", ws_conn)),
            disconnect_route_options=apigw.WebSocketRouteOptions(integration=ws_int("WsDisconnect", ws_conn)),
            default_route_options=apigw.WebSocketRouteOptions(integration=ws_int("WsDefault", ws_conn)))
        ws_stage = apigw.WebSocketStage(self, "WsStage", web_socket_api=ws, stage_name="demo", auto_deploy=True,
                                        throttle=apigw.ThrottleSettings(rate_limit=20, burst_limit=40))
        broadcaster = fn("broadcaster", "ws_handler.broadcast", memory=512, timeout=30,
                         extra_env={"WS_ENDPOINT": f"https://{ws.api_id}.execute-api.{region}.amazonaws.com/demo"})
        ws.grant_manage_connections(broadcaster)

        # ---------- case flow (Step Functions + Bedrock) ----------
        explain = fn("case-explain", "case_handler.explain_step", memory=512, timeout=60,
                     extra_env={"BEDROCK_MODEL_ID": BEDROCK_PROFILE})
        explain.add_to_role_policy(iam.PolicyStatement(
            actions=["bedrock:InvokeModel", "bedrock:Converse"],
            resources=[f"arn:aws:bedrock:{region}:{account}:inference-profile/{BEDROCK_PROFILE}",
                       "arn:aws:bedrock:*::foundation-model/anthropic.claude-haiku-5-5*"]))
        fallback = fn("case-fallback", "case_handler.fallback_step", memory=256, timeout=20)
        fallback_task = tasks.LambdaInvoke(self, "TemplateFallback", lambda_function=fallback, payload_response_only=True)
        explain_task = tasks.LambdaInvoke(self, "ExplainWithAI", lambda_function=explain, payload_response_only=True,
                                          retry_on_service_exceptions=True)
        explain_task.add_catch(fallback_task, errors=["States.ALL"], result_path="$.error")
        case_flow = sfn.StateMachine(
            self, "CaseFlow", state_machine_name=f"{PREFIX}-case-flow",
            definition_body=sfn.DefinitionBody.from_chainable(
                sfn.Pass(self, "OpenCase", comment="REVIEW or BLOCK decision: open a case and explain it").next(explain_task)),
            timeout=Duration.minutes(3),
            logs=sfn.LogOptions(destination=logs.LogGroup(self, "CaseFlowLogs", retention=logs.RetentionDays.ONE_WEEK,
                                                          removal_policy=RemovalPolicy.DESTROY),
                                level=sfn.LogLevel.ERROR))

        # ---------- audit log (EventBridge -> Firehose -> S3) ----------
        audit_bucket = s3.Bucket(self, "Audit", removal_policy=RemovalPolicy.DESTROY, auto_delete_objects=True,
                                 block_public_access=s3.BlockPublicAccess.BLOCK_ALL, enforce_ssl=True,
                                 encryption=s3.BucketEncryption.S3_MANAGED,
                                 lifecycle_rules=[s3.LifecycleRule(expiration=Duration.days(30))])
        audit_stream = firehose.DeliveryStream(
            self, "AuditStream", delivery_stream_name=f"{PREFIX}-audit",
            destination=firehose.S3Bucket(audit_bucket, buffering_interval=Duration.seconds(60),
                                          data_output_prefix="audit/!{timestamp:yyyy/MM/dd}/",
                                          error_output_prefix="errors/!{firehose:error-output-type}/!{timestamp:yyyy/MM/dd}/",
                                          processors=[firehose.AppendDelimiterToRecordProcessor()]))

        # ---------- routing ----------
        src = [ "quantia.demo" ]
        events.Rule(self, "ToConsole", event_bus=bus,
                    event_pattern=events.EventPattern(source=src, detail_type=[
                        "decision", "explanation_ready", "case_resolved", "sim_status", "config_changed"]),
                    targets=[targets.LambdaFunction(broadcaster, retry_attempts=1, max_event_age=Duration.minutes(2))])
        events.Rule(self, "OpenCases", event_bus=bus,
                    event_pattern=events.EventPattern(source=src, detail_type=["decision"], detail={
                        "decision": {"decision": ["REVIEW", "BLOCK"]}, "explanation_status": ["pending"]}),
                    targets=[targets.SfnStateMachine(case_flow)])
        events.Rule(self, "ToAudit", event_bus=bus,
                    event_pattern=events.EventPattern(source=src, detail_type=[
                        "decision", "case_resolved", "config_changed", "explanation_ready"]),
                    targets=[targets.FirehoseDeliveryStream(audit_stream)])

        self.api_base = f"{http.api_endpoint}/"
        self.ws_url = ws_stage.url
        cdk.CfnOutput(self, "ApiBase", value=self.api_base)
        cdk.CfnOutput(self, "WsUrl", value=self.ws_url)
        cdk.CfnOutput(self, "AuditBucket", value=audit_bucket.bucket_name)


class ConsoleStack(cdk.Stack):
    def __init__(self, scope: Construct, cid: str, *, frontend_dir: str, api_base: str, ws_url: str, **kw):
        super().__init__(scope, cid, **kw)
        bucket = s3.Bucket(self, "Site", removal_policy=RemovalPolicy.DESTROY, auto_delete_objects=True,
                           block_public_access=s3.BlockPublicAccess.BLOCK_ALL, enforce_ssl=True,
                           encryption=s3.BucketEncryption.S3_MANAGED)
        dist = cf.Distribution(
            self, "Cdn", comment="Quantia demo console",
            default_root_object="consola-demo.html",
            price_class=cf.PriceClass.PRICE_CLASS_100,
            default_behavior=cf.BehaviorOptions(
                origin=origins.S3BucketOrigin.with_origin_access_control(bucket),
                viewer_protocol_policy=cf.ViewerProtocolPolicy.REDIRECT_TO_HTTPS,
                cache_policy=cf.CachePolicy.CACHING_OPTIMIZED))
        config_js = f'window.QUANTIA_CONFIG = {{ apiBase: "{api_base}", wsUrl: "{ws_url}" }};\n'
        s3deploy.BucketDeployment(
            self, "Deploy", destination_bucket=bucket, distribution=dist, distribution_paths=["/*"],
            memory_limit=512,
            # The architecture page is internal only and never published; dev/ holds local tools.
            # config.js is generated here and replaces the committed placeholder.
            sources=[s3deploy.Source.asset(frontend_dir, exclude=["concepto-con-arquitectura.html", "config.js", "dev",
                                                                  "dev/*", ".*"]),
                     s3deploy.Source.data("config.js", config_js)])
        cdk.CfnOutput(self, "ConsoleUrl", value=f"https://{dist.distribution_domain_name}/")
