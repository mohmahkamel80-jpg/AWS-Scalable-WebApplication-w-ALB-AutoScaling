"""Static checks on template.yaml. No AWS account needed.

They protect the design: tier separation, the security group chain, private compute and data, scaling policies,
WAF coverage and the Multi-AZ database. A typo in any of these would otherwise only show up as a weaker system.
"""
import json
import re
import unittest

from cfn_loader import load, walk

TEMPLATE = load("template.yaml")
RES = TEMPLATE["Resources"]
PARAMS = TEMPLATE["Parameters"]
PSEUDO = {"AWS::AccountId", "AWS::Region", "AWS::Partition", "AWS::StackName", "AWS::URLSuffix", "AWS::NoValue"}


def of_type(kind):
    return {n: r for n, r in RES.items() if r["Type"] == kind}


def props(name):
    return RES[name]["Properties"]


def default(name):
    return PARAMS[name]["Default"]


def refs_in(node):
    for item in walk(node):
        if isinstance(item, dict):
            if "Ref" in item:
                yield item["Ref"]
            if "Fn::GetAtt" in item:
                target = item["Fn::GetAtt"]
                yield (target if isinstance(target, str) else target[0]).split(".")[0]
            if "Fn::Sub" in item:
                text = item["Fn::Sub"]
                text = text if isinstance(text, str) else text[0]
                for name in re.findall(r"\$\{([^}!]+)\}", text):
                    yield name.split(".")[0]


def user_data():
    return props("LaunchTemplate")["LaunchTemplateData"]["UserData"]["Fn::Base64"]["Fn::Sub"]


class StructureTests(unittest.TestCase):
    def test_references_resolve(self):
        known = set(RES) | set(PARAMS) | PSEUDO
        for name in refs_in(RES):
            self.assertIn(name, known, f"unknown reference {name}")
        for name in refs_in(TEMPLATE["Outputs"]):
            self.assertIn(name, known, f"unknown reference {name} in Outputs")

    def test_depends_on_and_conditions_resolve(self):
        for name, res in RES.items():
            deps = res.get("DependsOn", [])
            for dep in [deps] if isinstance(deps, str) else deps:
                self.assertIn(dep, RES, f"{name} depends on unknown {dep}")
            if "Condition" in res:
                self.assertIn(res["Condition"], TEMPLATE["Conditions"], name)

    def test_fits_direct_upload_limit(self):
        with open("template.yaml", "rb") as handle:
            self.assertLess(len(handle.read()), 51200)

    def test_no_resource_creates_a_password_or_key_pair(self):
        text = json.dumps(TEMPLATE)
        self.assertNotIn("MasterUserPassword", text.replace("ManageMasterUserPassword", ""))
        self.assertNotIn("KeyName", text)

    def test_outputs_exist_for_scripts(self):
        for key in ("LoadBalancerDnsName", "AutoScalingGroupName", "TargetGroupArn", "DatabaseEndpoint",
                    "AssetsBucketName", "CloudFrontDistributionId", "SessionAccessPolicyArn"):
            self.assertIn(key, TEMPLATE["Outputs"])


class NetworkTests(unittest.TestCase):
    TIERS = ("Public", "App", "Data")

    def test_each_tier_has_two_subnets_in_two_azs(self):
        for tier in self.TIERS:
            azs = [props(f"{tier}Subnet{x}")["AvailabilityZone"]["Fn::Select"][0] for x in "AB"]
            self.assertEqual(azs, [0, 1], tier)

    def test_cidr_blocks_are_distinct_and_inside_the_cidr_function_count(self):
        indexes = []
        for tier in self.TIERS:
            for x in "AB":
                select = props(f"{tier}Subnet{x}")["CidrBlock"]["Fn::Select"]
                cidr_args = select[1]["Fn::Cidr"]
                self.assertEqual(cidr_args[2], 8, "/24 blocks from a /16")
                self.assertLess(select[0], cidr_args[1])
                indexes.append(select[0])
        self.assertEqual(len(indexes), len(set(indexes)))
        self.assertTrue(default("VpcCidr").endswith("/16"))

    def test_only_public_subnets_could_ever_be_public_and_none_auto_assign(self):
        for name, res in of_type("AWS::EC2::Subnet").items():
            self.assertIs(res["Properties"]["MapPublicIpOnLaunch"], False, name)

    def test_public_route_table_goes_to_the_internet_gateway(self):
        route = props("PublicDefaultRoute")
        self.assertEqual(route["DestinationCidrBlock"], "0.0.0.0/0")
        self.assertEqual(route["GatewayId"], {"Ref": "InternetGateway"})
        self.assertEqual(RES["PublicDefaultRoute"]["DependsOn"], "GatewayAttachment")

    def test_each_app_route_table_uses_the_nat_gateway_of_its_own_az(self):
        for x in "AB":
            self.assertEqual(props(f"AppDefaultRoute{x}")["NatGatewayId"], {"Ref": f"NatGateway{x}"})
            self.assertEqual(props(f"AppDefaultRoute{x}")["RouteTableId"], {"Ref": f"AppRouteTable{x}"})
            self.assertEqual(props(f"NatGateway{x}")["SubnetId"], {"Ref": f"PublicSubnet{x}"})
            self.assertEqual(props(f"AppRouteTableAssoc{x}")["SubnetId"], {"Ref": f"AppSubnet{x}"})

    def test_data_tier_has_no_internet_route(self):
        routes = [r for r in of_type("AWS::EC2::Route").values()
                  if r["Properties"]["RouteTableId"] == {"Ref": "DataRouteTable"}]
        self.assertEqual(routes, [])
        for x in "AB":
            self.assertEqual(props(f"DataRouteTableAssoc{x}")["RouteTableId"], {"Ref": "DataRouteTable"})

    def test_network_acls_cover_every_subnet(self):
        assoc = {r["Properties"]["SubnetId"]["Ref"] for r in of_type("AWS::EC2::SubnetNetworkAclAssociation").values()}
        self.assertEqual(assoc, {f"{t}Subnet{x}" for t in self.TIERS for x in "AB"})

    def test_data_nacl_only_admits_mysql_from_the_app_subnets(self):
        inbound = [r["Properties"] for n, r in RES.items()
                   if r["Type"] == "AWS::EC2::NetworkAclEntry" and n.startswith("DataNaclIn")]
        self.assertEqual(len(inbound), 2)
        for entry in inbound:
            self.assertEqual(entry["PortRange"], {"From": 3306, "To": 3306})
            self.assertEqual(entry["CidrBlock"]["Fn::Select"][0] in (11, 12), True)
        self.assertEqual(sorted(e["CidrBlock"]["Fn::Select"][0] for e in inbound), [11, 12])

    def test_public_nacl_inbound_ports(self):
        ports = {(r["Properties"]["PortRange"]["From"], r["Properties"]["PortRange"]["To"])
                 for n, r in RES.items() if n.startswith("PublicNaclIn") and "PortRange" in r["Properties"]}
        self.assertEqual(ports, {(80, 80), (443, 443), (1024, 65535)})


class SecurityGroupTests(unittest.TestCase):
    def test_nothing_but_the_alb_is_open_to_the_internet(self):
        for name, res in of_type("AWS::EC2::SecurityGroup").items():
            for rule in res["Properties"].get("SecurityGroupIngress", []):
                if rule.get("CidrIp") == "0.0.0.0/0":
                    self.assertEqual(name, "AlbSecurityGroup")
                    self.assertIn(rule["FromPort"], (80, 443))

    def test_no_ssh_anywhere(self):
        for res in RES.values():
            for item in walk(res):
                if isinstance(item, dict) and "FromPort" in item and "ToPort" in item:
                    self.assertFalse(item["FromPort"] <= 22 <= item["ToPort"] and item["FromPort"] != -1)

    def test_web_accepts_only_the_alb_group_on_80(self):
        rule = props("WebFromAlb")
        self.assertEqual((rule["FromPort"], rule["ToPort"]), (80, 80))
        self.assertEqual(rule["SourceSecurityGroupId"], {"Ref": "AlbSecurityGroup"})
        self.assertNotIn("SecurityGroupIngress", props("WebSecurityGroup"))

    def test_database_accepts_only_the_web_group_on_3306(self):
        rule = props("DbFromWeb")
        self.assertEqual((rule["FromPort"], rule["ToPort"]), (3306, 3306))
        self.assertEqual(rule["SourceSecurityGroupId"], {"Ref": "WebSecurityGroup"})
        self.assertNotIn("SecurityGroupIngress", props("DbSecurityGroup"))

    def test_alb_can_only_talk_to_the_web_group(self):
        egress = props("AlbSecurityGroup")["SecurityGroupEgress"]
        self.assertEqual(len(egress), 1)
        self.assertEqual(egress[0]["DestinationSecurityGroupId"], {"Ref": "WebSecurityGroup"})


class LoadBalancerTests(unittest.TestCase):
    def test_alb_is_internet_facing_in_public_subnets(self):
        alb = props("LoadBalancer")
        self.assertEqual(alb["Scheme"], "internet-facing")
        self.assertEqual(alb["Subnets"], [{"Ref": "PublicSubnetA"}, {"Ref": "PublicSubnetB"}])
        self.assertEqual(alb["SecurityGroups"], [{"Ref": "AlbSecurityGroup"}])

    def test_target_group_health_check(self):
        tg = props("TargetGroup")
        self.assertEqual(tg["HealthCheckPath"], "/health")
        self.assertEqual(tg["Matcher"], {"HttpCode": "200"})
        self.assertLess(tg["HealthyThresholdCount"], tg["UnhealthyThresholdCount"] + 1)
        self.assertLessEqual(tg["HealthCheckIntervalSeconds"], 30)

    def test_https_is_conditional_and_redirects_http(self):
        self.assertEqual(RES["HttpsListener"]["Condition"], "HasCertificate")
        self.assertEqual(props("HttpsListener")["SslPolicy"], "ELBSecurityPolicy-TLS13-1-2-2021-06")
        branches = props("HttpListener")["DefaultActions"]["Fn::If"]
        self.assertEqual(branches[0], "HasCertificate")
        self.assertEqual(branches[1][0]["Type"], "redirect")
        self.assertEqual(branches[2][0]["Type"], "forward")

    def test_listener_rules(self):
        rules = {n: props(n) for n in ("BlockAdminRule", "StatusRule")}
        self.assertLess(rules["BlockAdminRule"]["Priority"], rules["StatusRule"]["Priority"])
        block = rules["BlockAdminRule"]
        self.assertEqual(block["Actions"][0]["FixedResponseConfig"]["StatusCode"], "403")
        self.assertIn("/admin/*", block["Conditions"][0]["PathPatternConfig"]["Values"])
        self.assertEqual(rules["StatusRule"]["Actions"][0]["FixedResponseConfig"]["StatusCode"], "200")
        for rule in rules.values():
            self.assertEqual(rule["ListenerArn"]["Fn::If"][0], "HasCertificate")


class WafTests(unittest.TestCase):
    def test_web_acl_is_regional_and_attached_to_the_alb(self):
        self.assertEqual(props("WebAcl")["Scope"], "REGIONAL")
        assoc = props("WebAclAssociation")
        self.assertEqual(assoc["ResourceArn"], {"Ref": "LoadBalancer"})
        self.assertEqual(assoc["WebACLArn"], {"Fn::GetAtt": "WebAcl.Arn"})

    def test_managed_rule_groups_and_rate_limit(self):
        rules = props("WebAcl")["Rules"]
        groups = {r["Statement"]["ManagedRuleGroupStatement"]["Name"] for r in rules if "ManagedRuleGroupStatement" in r["Statement"]}
        self.assertTrue({"AWSManagedRulesCommonRuleSet", "AWSManagedRulesSQLiRuleSet",
                         "AWSManagedRulesKnownBadInputsRuleSet"} <= groups)
        rate = [r for r in rules if "RateBasedStatement" in r["Statement"]]
        self.assertEqual(len(rate), 1)
        self.assertEqual(rate[0]["Action"], {"Block": {}})
        priorities = [r["Priority"] for r in rules]
        self.assertEqual(len(priorities), len(set(priorities)))
        for r in rules:
            self.assertTrue(r["VisibilityConfig"]["CloudWatchMetricsEnabled"])


class ComputeTests(unittest.TestCase):
    def test_asg_runs_in_private_app_subnets_with_elb_health_checks(self):
        asg = props("AutoScalingGroup")
        self.assertEqual(asg["VPCZoneIdentifier"], [{"Ref": "AppSubnetA"}, {"Ref": "AppSubnetB"}])
        self.assertEqual(asg["HealthCheckType"], "ELB")
        self.assertEqual(asg["TargetGroupARNs"], [{"Ref": "TargetGroup"}])
        self.assertGreater(asg["HealthCheckGracePeriod"], 120)

    def test_size_defaults_make_sense(self):
        self.assertGreaterEqual(default("MinSize"), 2, "one instance per AZ")
        self.assertLessEqual(default("MinSize"), default("DesiredCapacity"))
        self.assertLessEqual(default("DesiredCapacity"), default("MaxSize"))

    def test_launch_template_is_hardened(self):
        data = props("LaunchTemplate")["LaunchTemplateData"]
        self.assertEqual(data["MetadataOptions"]["HttpTokens"], "required")
        self.assertNotIn("KeyName", data)
        self.assertNotIn("NetworkInterfaces", data)
        self.assertTrue(data["BlockDeviceMappings"][0]["Ebs"]["Encrypted"])
        self.assertEqual(data["SecurityGroupIds"], [{"Ref": "WebSecurityGroup"}])

    def test_instance_role_enables_session_manager_and_reads_only_the_db_secret(self):
        role = props("InstanceRole")
        self.assertTrue(any("AmazonSSMManagedInstanceCore" in json.dumps(p) for p in role["ManagedPolicyArns"]))
        statements = role["Policies"][0]["PolicyDocument"]["Statement"]
        self.assertEqual([s["Action"] for s in statements], ["secretsmanager:GetSecretValue"])
        self.assertNotEqual(statements[0]["Resource"], "*")

    def test_user_data_app_compiles_and_has_the_health_endpoint(self):
        text = user_data()
        python = text.split("<<'PYEOF'\n")[1].split("PYEOF")[0]
        compile(python, "app.py", "exec")
        self.assertNotIn("${", python, "Fn::Sub would try to substitute it")
        for needle in ('"/health"', '"/db"', "ENABLE_BURN"):
            self.assertIn(needle, python)
        self.assertIn("systemctl enable --now web.service", text)

    def test_burn_endpoint_is_off_by_default(self):
        self.assertEqual(default("EnableLoadEndpoint"), "false")
        self.assertIn("ENABLE_BURN=${EnableLoadEndpoint}", user_data())

    def test_session_access_policy_is_limited_to_project_instances(self):
        statements = props("SessionAccessPolicy")["PolicyDocument"]["Statement"]
        start = statements[0]
        self.assertEqual(start["Action"], "ssm:StartSession")
        self.assertEqual(start["Condition"]["StringEquals"]["aws:ResourceTag/Project"], {"Ref": "ProjectName"})
        tags = {t["Key"] for t in props("AutoScalingGroup")["Tags"]}
        self.assertIn("Project", tags)


class ScalingTests(unittest.TestCase):
    def test_target_tracking_on_average_cpu(self):
        cfg = props("TargetTrackingPolicy")
        self.assertEqual(cfg["PolicyType"], "TargetTrackingScaling")
        self.assertEqual(cfg["TargetTrackingConfiguration"]["PredefinedMetricSpecification"]["PredefinedMetricType"],
                         "ASGAverageCPUUtilization")
        self.assertEqual(cfg["TargetTrackingConfiguration"]["TargetValue"], {"Ref": "CpuTargetValue"})
        self.assertEqual(default("CpuTargetValue"), 50)

    def test_step_scaling_steps_are_contiguous_and_grow(self):
        policy = props("StepScaleOutPolicy")
        self.assertEqual(policy["PolicyType"], "StepScaling")
        steps = policy["StepAdjustments"]
        self.assertEqual(steps[0]["MetricIntervalLowerBound"], 0)
        self.assertEqual(steps[0]["MetricIntervalUpperBound"], steps[1]["MetricIntervalLowerBound"])
        self.assertNotIn("MetricIntervalUpperBound", steps[1])
        self.assertLess(steps[0]["ScalingAdjustment"], steps[1]["ScalingAdjustment"])
        self.assertGreater(steps[0]["ScalingAdjustment"], 0)

    def test_step_alarm_triggers_the_policy_above_the_threshold(self):
        alarm = props("HighCpuStepAlarm")
        self.assertEqual(alarm["ComparisonOperator"], "GreaterThanThreshold")
        self.assertEqual(alarm["Threshold"], {"Ref": "StepScalingCpuThreshold"})
        self.assertIn({"Ref": "StepScaleOutPolicy"}, alarm["AlarmActions"])
        self.assertIn({"Ref": "AlarmTopic"}, alarm["AlarmActions"])
        self.assertGreater(default("StepScalingCpuThreshold"), default("CpuTargetValue"))


class DatabaseTests(unittest.TestCase):
    def test_multi_az_private_encrypted(self):
        db = props("Database")
        self.assertIs(db["MultiAZ"], True)
        self.assertIs(db["PubliclyAccessible"], False)
        self.assertIs(db["StorageEncrypted"], True)
        self.assertGreaterEqual(db["BackupRetentionPeriod"], 1)
        self.assertEqual(db["Engine"], "mysql")

    def test_password_is_managed_by_rds(self):
        self.assertIs(props("Database")["ManageMasterUserPassword"], True)

    def test_subnet_group_uses_only_data_subnets(self):
        self.assertEqual(props("DbSubnetGroup")["SubnetIds"], [{"Ref": "DataSubnetA"}, {"Ref": "DataSubnetB"}])
        self.assertEqual(props("Database")["VPCSecurityGroups"], [{"Ref": "DbSecurityGroup"}])


class StaticAssetsTests(unittest.TestCase):
    def test_bucket_is_private(self):
        block = props("AssetsBucket")["PublicAccessBlockConfiguration"]
        self.assertTrue(all(block.values()) and len(block) == 4)

    def test_only_cloudfront_may_read_and_only_over_tls(self):
        statements = props("AssetsBucketPolicy")["PolicyDocument"]["Statement"]
        allow = [s for s in statements if s["Effect"] == "Allow"]
        self.assertEqual(len(allow), 1)
        self.assertEqual(allow[0]["Principal"], {"Service": "cloudfront.amazonaws.com"})
        self.assertIn("AWS:SourceArn", allow[0]["Condition"]["StringEquals"])
        deny = [s for s in statements if s["Effect"] == "Deny"][0]
        self.assertEqual(deny["Condition"]["Bool"]["aws:SecureTransport"], "false")

    def test_distribution_uses_origin_access_control_and_https(self):
        config = props("Distribution")["DistributionConfig"]
        origin = config["Origins"][0]
        self.assertEqual(origin["OriginAccessControlId"], {"Fn::GetAtt": "AssetsOriginAccessControl.Id"})
        self.assertEqual(origin["S3OriginConfig"], {"OriginAccessIdentity": ""})
        self.assertEqual(config["DefaultCacheBehavior"]["ViewerProtocolPolicy"], "redirect-to-https")
        self.assertTrue(config["DefaultCacheBehavior"]["Compress"])
        self.assertEqual(props("AssetsOriginAccessControl")["OriginAccessControlConfig"]["SigningBehavior"], "always")


class DnsAndMonitoringTests(unittest.TestCase):
    def test_route53_alias_is_optional_and_evaluates_health(self):
        self.assertEqual(RES["AppAliasRecord"]["Condition"], "HasDomain")
        alias = props("AppAliasRecord")["AliasTarget"]
        self.assertEqual(alias["DNSName"], {"Fn::GetAtt": "LoadBalancer.DNSName"})
        self.assertIs(alias["EvaluateTargetHealth"], True)

    def test_route53_health_check_uses_the_health_path(self):
        cfg = props("HealthCheck")["HealthCheckConfig"]
        self.assertEqual(cfg["ResourcePath"], "/health")
        self.assertEqual(cfg["Type"], "HTTP")

    def test_alarms_notify_sns(self):
        for name in ("UnhealthyHostsAlarm", "Target5xxAlarm", "DbCpuAlarm", "DbStorageAlarm", "HighCpuStepAlarm"):
            self.assertIn({"Ref": "AlarmTopic"}, props(name)["AlarmActions"], name)

    def test_email_subscription_is_optional(self):
        sub = props("AlarmTopic")["Subscription"]["Fn::If"]
        self.assertEqual(sub[0], "HasAlarmEmail")

    def test_dashboard_body_is_valid_json_after_substitution(self):
        body = props("Dashboard")["DashboardBody"]["Fn::Sub"]
        names = set(re.findall(r"\$\{([^}]+)\}", body))
        known = set(RES) | set(PARAMS) | PSEUDO
        for name in names:
            self.assertIn(name.split(".")[0], known, name)
        parsed = json.loads(re.sub(r"\$\{[^}]+\}", "1", body).replace('"1"', '"x"'))
        self.assertGreaterEqual(len(parsed["widgets"]), 6)


if __name__ == "__main__":
    unittest.main()
