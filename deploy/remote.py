import sys, os, stat
import paramiko

HOST = "YOUR_SERVER_IP"
PORT = 22
USER = "root"
PASSWORD = "<REDACTED_PASSWORD>"


def connect():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASSWORD, timeout=30)
    return c


def run(cmd, c=None):
    own = c is None
    if own:
        c = connect()
    stdin, stdout, stderr = c.exec_command(cmd, timeout=600)
    out = stdout.read().decode("utf-8", "ignore")
    err = stderr.read().decode("utf-8", "ignore")
    rc = stdout.channel.recv_exit_status()
    if own:
        c.close()
    return rc, out, err


def put(local, remote, c=None):
    own = c is None
    if own:
        c = connect()
    sftp = c.open_sftp()
    sftp.put(local, remote)
    sftp.close()
    if own:
        c.close()


def put_dir(local_dir, remote_dir, c=None):
    own = c is None
    if own:
        c = connect()
    sftp = c.open_sftp()
    try:
        sftp.mkdir(remote_dir)
    except IOError:
        pass
    for root, dirs, files in os.walk(local_dir):
        rel = os.path.relpath(root, local_dir)
        cur_remote = remote_dir if rel == "." else remote_dir + "/" + rel.replace("\\", "/")
        for d in dirs:
            try:
                sftp.mkdir(cur_remote + "/" + d)
            except IOError:
                pass
        for f in files:
            lp = os.path.join(root, f)
            rp = cur_remote + "/" + f
            sftp.put(lp, rp)
    sftp.close()
    if own:
        c.close()


if __name__ == "__main__":
    mode = sys.argv[1]
    if mode == "run":
        rc, out, err = run(sys.argv[2])
        print(out, end="")
        if err:
            print("STDERR:", err, end="")
        print("__RC__", rc)
    elif mode == "put":
        put(sys.argv[2], sys.argv[3])
        print("uploaded", sys.argv[2], "->", sys.argv[3])
    elif mode == "putdir":
        put_dir(sys.argv[2], sys.argv[3])
        print("uploaded dir", sys.argv[2], "->", sys.argv[3])
    else:
        print("unknown mode", mode)
