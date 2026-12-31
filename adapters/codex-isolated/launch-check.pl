# Usage: launch-check.pl RECEIPT sync|run KIT PYTHON HEALTH_URL PROXY_PORT
# Repeats every observation recorded by neutrino2_kit/launch_receipt.py, then asks both
# services for their health. Exit 0: config current, services ready. Exit 10: config
# current only. Anything else: unknown, so the launcher must do the full work.
# No modules: loading them would cost more than the checks. The receipt is data only.
use strict;

my ($receipt, $mode, $kit, $python, $url, $proxy_port) = @ARGV;

sub content {
    my ($path) = @_;
    open(my $f, '<', $path) or exit 1;
    binmode $f;
    local $/;
    my $data = <$f>;
    return defined $data ? $data : '';
}

# Private to this user, complete and undamaged.
my @info = lstat $receipt or exit 1;
exit 1 unless -f _ && $info[4] == $> && !($info[2] & 077);
my $data = content($receipt);
$data =~ /\Aneutrino2-launch-1 (\d{1,9})\n/ or exit 1;
my ($start, $size) = ($+[0], $1);
exit 1 unless length($data) == $start + 2 * $size;
my $body = substr($data, $start, $size);
exit 1 unless $body eq substr($data, $start + $size);

my @fields = split /\0/, $body, -1;
exit 1 if !@fields || @fields % 3;
my ($home, $activity);

sub identity {
    my @s = stat $_[0];
    return "$s[0] $s[1]" if @s;
    exit 1 unless $! == 2 || $! == 20;    # ENOENT, ENOTDIR
    return '';
}

while (@fields) {
    my ($kind, $path, $value) = splice @fields, 0, 3;
    my $ok;
    if ($kind eq 'H') { $ok = defined $home && identity($path) ne $home }
    elsif ($kind eq 'A') { $ok = defined $home && identity($path) eq $home }
    elsif ($kind eq 'N') { $ok = !defined readlink $path }
    elsif ($kind eq 'L') { my $t = readlink $path; $ok = defined $t && $t eq $value }
    elsif ($kind eq 'E') { $ok = identity($path) ne '' }
    elsif ($kind eq 'M') { $ok = identity($path) eq '' }
    elsif ($kind eq 'I') { my @s = stat $path; $ok = @s && "$s[1] $s[7] $s[9] $s[10]" eq $value }
    elsif ($kind eq 'V') { $ok = defined $ENV{$path} && $ENV{$path} eq $value }
    elsif ($kind eq 'U') { $ok = !defined $ENV{$path} }
    elsif ($kind eq 'P') { $ok = (defined $ENV{$path} ? $ENV{$path} : '') eq $value }
    elsif ($kind eq 'K') { $ok = $path eq $kit && $value eq $python }
    elsif ($kind eq 'C') { $ok = -f $path && content($path) eq $value }
    elsif ($kind eq 'O') { $ok = lstat($path) && -f _ && content($path) eq $value }
    elsif ($kind eq 'D') { $home = identity($path); $ok = $home ne '' }
    elsif ($kind eq 'T') { $activity = $path; $ok = 1 }
    exit 1 unless $ok;
}
exit 1 unless defined $activity;
exit 10 if $mode ne 'run';

# Only a plain direct request is understood here. Everything else goes to the full check.
exit 10 if grep { defined $ENV{$_} && $ENV{$_} ne '' } qw(http_proxy HTTP_PROXY all_proxy ALL_PROXY);
$url =~ m{\Ahttp://127\.0\.0\.1(?::(\d{1,5}))?(/[!-"\$-~]*)?\z} or exit 10;
my ($port, $target) = (defined $1 ? $1 : 80, defined $2 ? $2 : '/');
exit 10 unless $proxy_port =~ /\A\d{1,5}\z/;

sub get {
    my ($to, $path) = @_;
    my $address = $^O =~ /darwin|bsd/
        ? pack('CCnC4x8', 16, 2, $to, 127, 0, 0, 1)
        : pack('SnC4x8', 2, $to, 127, 0, 0, 1);
    my $reply = eval {
        local $SIG{ALRM} = sub { die "timeout\n" };
        local $SIG{PIPE} = sub { die "closed\n" };
        alarm 1;
        socket(my $s, 2, 1, 6) or die;
        connect($s, $address) or die;
        my $request = "GET $path HTTP/1.1\r\nHost: 127.0.0.1:$to\r\nAccept: */*\r\n"
            . "User-Agent: neutrino2-launch\r\nConnection: close\r\n\r\n";
        syswrite($s, $request) == length $request or die;
        my ($in, $head, $length) = ('');
        while (1) {
            if (!defined $head && (my $end = index($in, "\r\n\r\n")) >= 0) {
                $head = substr($in, 0, $end + 2);
                $in = substr($in, $end + 4);
                $head =~ m{\AHTTP/1\.[01] 2\d\d[ \r]} or die;
                die if $head =~ /^(?:transfer|content)-encoding[ \t]*:/mi;
                my @lengths = $head =~ /^content-length[ \t]*:[ \t]*([^\r\n]*?)[ \t]*\r$/mig;
                die if @lengths > 1 || (@lengths && $lengths[0] !~ /\A\d{1,8}\z/);
                $length = $lengths[0];
            }
            last if defined $length && length($in) >= $length;
            my $n = sysread($s, $in, 65536, length $in);
            defined $n or die;
            if (!$n) {
                die if !defined $head || defined $length;
                last;
            }
            die if length $in > 4_000_000;
        }
        [substr($head, 9, 3), defined $length ? substr($in, 0, $length) : $in];
    };
    alarm 0;
    return $reply;
}

# Accept strict JSON only. Nested or escaped look-alikes must not count as the service.
my $ws = qr/[ \t\r\n]*+/;
my $string = qr/"(?:[^"\\\x00-\x1f]++|\\(?:["\\\/bfnrt]|u[0-9a-fA-F]{4}))*+"/;
my $value = qr/(?<v>$string|-?(?:0|[1-9]\d{0,300})(?:\.\d+)?(?:[eE][-+]?\d+)?|true|false|null
    |\{$ws(?:$string$ws:$ws(?&v)$ws(?:,$ws$string$ws:$ws(?&v)$ws)*+)?\}
    |\[$ws(?:(?&v)$ws(?:,$ws(?&v)$ws)*+)?\])/x;

sub ready {
    my ($json) = @_;
    my $text = $json;
    return 0 if $json =~ /\xed[\xa0-\xbf]/ || ($json =~ /[^\x00-\x7f]/ && !utf8::decode($text));
    my %top;
    $json =~ /\G$ws\{/gc or return 0;
    while (1) {
        $json =~ /\G$ws($string)$ws:$ws/gc or return 0;
        my $key = $1;
        return 0 if $key =~ /\\/;
        $json =~ /\G$value$ws([,}])/gc or return 0;
        $top{$key} = $1;
        last if $2 eq '}';
    }
    return $json =~ /\G$ws\z/gc
        && defined $top{'"model"'} && $top{'"model"'} eq '"neutrino-2"'
        && defined $top{'"status"'} && $top{'"status"'} eq '"ok"';
}

my $health = get($port, $target);
exit 10 unless $health && $health->[0] == 200 && ready($health->[1]);
if (!utime undef, undef, $activity) {
    my $folder = $activity;
    $folder =~ s{/[^/]*\z}{};
    mkdir $folder, 0700;
    open(my $f, '>>', $activity);
}
exit(get($proxy_port, '/_proxy_health') ? 0 : 10);
