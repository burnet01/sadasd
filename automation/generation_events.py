import json

def emit_task_progress(task_index, task_count, step, steps, label):
    print(json.dumps({'type': 'task_progress', 'index': int(task_index), 'total': int(task_count), 'step': int(step), 'steps': int(steps), 'label': str(label or '').strip()}), flush=True)

def count_registration_steps(account, verify_email, phone_verification, humanize_profile_pic, profile_pics_folder, join_servers=False):
    steps = 5
    if verify_email and account.get('email_source') in ('luna_mail', 'cybertemp', 'own_mail', 'gmail_alias'):
        steps += 1
    if join_servers:
        steps += 1
        if phone_verification:
            steps += 1
    elif phone_verification:
        steps += 1
    if humanize_profile_pic:
        steps += 1
    return steps

