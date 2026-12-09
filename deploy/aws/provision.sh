#!/usr/bin/env bash
# LeadBeast AWS provisioning — Option B (EC2 + RDS Postgres, free-tier).
#
# Creates:
#   - Security group for RDS (allow 5432 from EC2 SG)
#   - Security group for EC2 (allow 22, 80, 443 from internet)
#   - RDS db.t3.micro Postgres 16 with PostGIS (public-access OFF, inside VPC)
#   - EC2 t2.micro Ubuntu 24.04 with user-data that installs Docker + clones
#     the repo + brings the stack up
#   - EC2 key pair + Elastic IP
#
# Idempotent: re-running with existing names is safe (checks + reuses).

set -euo pipefail

REGION="${REGION:-ap-southeast-2}"
NAME="leadbeast"
AMI_SSM="/aws/service/canonical/ubuntu/server/24.04/stable/current/amd64/hvm/ebs-gp3/ami-id"

echo "[1/7] Default VPC + subnets"
VPC=$(aws --region "$REGION" ec2 describe-vpcs \
  --filters "Name=is-default,Values=true" --query 'Vpcs[0].VpcId' --output text)
SUBNET_IDS=$(aws --region "$REGION" ec2 describe-subnets \
  --filters "Name=vpc-id,Values=$VPC" "Name=default-for-az,Values=true" \
  --query 'Subnets[].SubnetId' --output text)
SUBNET_FIRST=$(echo "$SUBNET_IDS" | awk '{print $1}')
echo "  VPC=$VPC  subnets=$SUBNET_IDS  first=$SUBNET_FIRST"

echo "[2/7] Security groups"
EC2_SG=$(aws --region "$REGION" ec2 describe-security-groups \
  --filters "Name=group-name,Values=${NAME}-ec2-sg" "Name=vpc-id,Values=$VPC" \
  --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || echo None)
if [ "$EC2_SG" = "None" ] || [ -z "$EC2_SG" ]; then
  EC2_SG=$(aws --region "$REGION" ec2 create-security-group \
    --group-name "${NAME}-ec2-sg" --description "LeadBeast EC2" --vpc-id "$VPC" \
    --query 'GroupId' --output text)
  aws --region "$REGION" ec2 authorize-security-group-ingress --group-id "$EC2_SG" \
    --protocol tcp --port 22  --cidr 0.0.0.0/0 >/dev/null
  aws --region "$REGION" ec2 authorize-security-group-ingress --group-id "$EC2_SG" \
    --protocol tcp --port 80  --cidr 0.0.0.0/0 >/dev/null
  aws --region "$REGION" ec2 authorize-security-group-ingress --group-id "$EC2_SG" \
    --protocol tcp --port 443 --cidr 0.0.0.0/0 >/dev/null
fi
echo "  EC2 SG: $EC2_SG"

RDS_SG=$(aws --region "$REGION" ec2 describe-security-groups \
  --filters "Name=group-name,Values=${NAME}-rds-sg" "Name=vpc-id,Values=$VPC" \
  --query 'SecurityGroups[0].GroupId' --output text 2>/dev/null || echo None)
if [ "$RDS_SG" = "None" ] || [ -z "$RDS_SG" ]; then
  RDS_SG=$(aws --region "$REGION" ec2 create-security-group \
    --group-name "${NAME}-rds-sg" --description "LeadBeast RDS" --vpc-id "$VPC" \
    --query 'GroupId' --output text)
  aws --region "$REGION" ec2 authorize-security-group-ingress --group-id "$RDS_SG" \
    --protocol tcp --port 5432 --source-group "$EC2_SG" >/dev/null
fi
echo "  RDS SG: $RDS_SG"

echo "[3/7] RDS subnet group"
if ! aws --region "$REGION" rds describe-db-subnet-groups \
  --db-subnet-group-name "${NAME}-subnet-group" >/dev/null 2>&1; then
  aws --region "$REGION" rds create-db-subnet-group \
    --db-subnet-group-name "${NAME}-subnet-group" \
    --db-subnet-group-description "LeadBeast RDS subnets" \
    --subnet-ids $SUBNET_IDS >/dev/null
fi
echo "  subnet group: ${NAME}-subnet-group"

echo "[4/7] SSH key pair"
KEY_FILE="$HOME/.ssh/${NAME}.pem"
if ! aws --region "$REGION" ec2 describe-key-pairs --key-names "${NAME}-key" >/dev/null 2>&1; then
  aws --region "$REGION" ec2 create-key-pair --key-name "${NAME}-key" \
    --query 'KeyMaterial' --output text > "$KEY_FILE"
  chmod 600 "$KEY_FILE"
  echo "  wrote $KEY_FILE"
else
  echo "  reusing existing key pair ${NAME}-key (ensure $KEY_FILE exists)"
fi

echo "[5/7] RDS Postgres"
if ! aws --region "$REGION" rds describe-db-instances \
  --db-instance-identifier "${NAME}-db" >/dev/null 2>&1; then
  RDS_PW=$(openssl rand -base64 24 | tr -d "=+/")
  aws --region "$REGION" rds create-db-instance \
    --db-instance-identifier "${NAME}-db" \
    --db-instance-class db.t3.micro \
    --engine postgres \
    --engine-version 16.16 \
    --master-username lb \
    --master-user-password "$RDS_PW" \
    --allocated-storage 20 \
    --db-subnet-group-name "${NAME}-subnet-group" \
    --vpc-security-group-ids "$RDS_SG" \
    --no-publicly-accessible \
    --backup-retention-period 0 \
    --storage-type gp3 \
    --db-name lb \
    --no-multi-az \
    --no-auto-minor-version-upgrade \
    --no-deletion-protection >/dev/null
  mkdir -p "$HOME/.aws/vault"
  echo "$RDS_PW" > "$HOME/.aws/vault/leadbeast-rds-password.txt"
  chmod 600 "$HOME/.aws/vault/leadbeast-rds-password.txt"
  echo "  RDS creating. Password saved to $HOME/.aws/vault/leadbeast-rds-password.txt"
else
  echo "  RDS already exists"
fi

echo "[6/7] EC2 instance"
# Prefer SSM (needs ssm:GetParameter); fall back to describe-images on failure.
AMI=$(aws --region "$REGION" ssm get-parameter --name "$AMI_SSM" \
  --query 'Parameter.Value' --output text 2>/dev/null || true)
if [ -z "$AMI" ] || [ "$AMI" = "None" ]; then
  echo "  SSM denied; querying Canonical AMIs directly"
  AMI=$(aws --region "$REGION" ec2 describe-images \
    --owners 099720109477 \
    --filters "Name=name,Values=ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*" \
              "Name=state,Values=available" \
    --query 'sort_by(Images, &CreationDate)[-1].ImageId' \
    --output text)
fi
echo "  AMI: $AMI"
EXISTING=$(aws --region "$REGION" ec2 describe-instances \
  --filters "Name=tag:Name,Values=${NAME}-app" "Name=instance-state-name,Values=running,pending,stopped" \
  --query 'Reservations[0].Instances[0].InstanceId' --output text 2>/dev/null || echo None)
if [ "$EXISTING" = "None" ] || [ -z "$EXISTING" ]; then
  USERDATA_B64=$(base64 -w0 deploy/aws/userdata.sh)
  INSTANCE=$(aws --region "$REGION" ec2 run-instances \
    --image-id "$AMI" \
    --instance-type t3.micro \
    --key-name "${NAME}-key" \
    --security-group-ids "$EC2_SG" \
    --subnet-id "$SUBNET_FIRST" \
    --associate-public-ip-address \
    --block-device-mappings 'DeviceName=/dev/sda1,Ebs={VolumeSize=20,VolumeType=gp3}' \
    --user-data "$USERDATA_B64" \
    --tag-specifications "ResourceType=instance,Tags=[{Key=Name,Value=${NAME}-app}]" \
    --query 'Instances[0].InstanceId' --output text)
  echo "  launched $INSTANCE"
else
  INSTANCE=$EXISTING
  echo "  reusing instance $INSTANCE"
fi

echo "[7/7] Status"
aws --region "$REGION" ec2 wait instance-running --instance-ids "$INSTANCE"
PUBLIC_IP=$(aws --region "$REGION" ec2 describe-instances --instance-ids "$INSTANCE" \
  --query 'Reservations[0].Instances[0].PublicIpAddress' --output text)
PUBLIC_DNS=$(aws --region "$REGION" ec2 describe-instances --instance-ids "$INSTANCE" \
  --query 'Reservations[0].Instances[0].PublicDnsName' --output text)
echo
echo "┏━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┓"
echo "┃ LeadBeast AWS provisioning complete                        ┃"
echo "┣━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┫"
echo "  Region:        $REGION"
echo "  EC2 instance:  $INSTANCE"
echo "  Public IP:     $PUBLIC_IP"
echo "  Public DNS:    $PUBLIC_DNS"
echo "  SSH key:       $KEY_FILE"
echo "  RDS endpoint:  (polling — run: aws --region $REGION rds describe-db-instances --db-instance-identifier ${NAME}-db --query 'DBInstances[0].Endpoint.Address' --output text)"
echo "  DB password:   $HOME/.aws/vault/leadbeast-rds-password.txt"
echo "  URL:           http://$PUBLIC_IP   (once user-data completes, ~5-10 min)"
echo "┗━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━┛"
