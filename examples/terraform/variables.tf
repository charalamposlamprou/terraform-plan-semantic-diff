variable "environment" {
  type = string
}

variable "region" {
  type    = string
  default = "us-east-1"
}

variable "vpc_cidr" {
  type = string
}

variable "db_instance_class" {
  type = string
}

variable "api_desired_count" {
  type = number
}

# Supplied by the pipeline as TF_VAR_db_password, never committed.
variable "db_password" {
  type      = string
  sensitive = true
}
