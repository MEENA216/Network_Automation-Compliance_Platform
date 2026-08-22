from netmiko import ConnectHandler

device = {
    "device_type": "arista_eos",
    "host": "clab-enterprise-core1",
    "username": "admin",
    "password": "admin",
}

with ConnectHandler(**device) as conn:
    print("PROMPT:", conn.find_prompt())
    print(conn.send_command("show version | include Software image version"))
