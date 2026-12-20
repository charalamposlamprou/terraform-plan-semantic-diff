output "bastion_public_ip" {
  value = aws_instance.bastion.public_ip
}

output "db_connection_string" {
  value     = "postgres://shop:${var.db_password}@${aws_db_instance.main.address}:5432/shop"
  sensitive = true
}
