"""External development builder. Executes current candidate, never writes repairs."""
import hashlib,json,pathlib,subprocess,time
from .source import save,sha,clean_replay
SERIES={'focal':'20.04','jammy':'22.04','kinetic':'22.10','mantic':'23.10','noble':'24.04','oracular':'24.10','plucky':'25.04','questing':'25.10','resolute':'26.04'}
CACHES={'cysignals':'bb-cysignals-buildcache:temp','libbpp-raa':'bb-libbpp-jammy-buildcache:temp','libbpp-core':'bb-libbpp-jammy-buildcache:temp','libbpp-seq':'bb-libbpp-jammy-buildcache:temp','libbpp-popgen':'bb-libbpp-jammy-buildcache:temp','r-cran-digest':'bb-r-digest-aptstate:temp'}
SCRIPT=r'''set -eu
printf dependencies > /results/phase
opts='-o Acquire::https::CaInfo=/host-ca.crt -o Acquire::Retries=2'
mkdir -p /build
cp -a /source /build/repo
cd /build/repo
if ! dpkg-checkbuilddeps; then
  find /etc/apt -maxdepth 2 -type f \( -name '*.sources' -o -name '*.list' \) -exec sed -i 's@http://@https://@g' {} +
  if ! apt-get $opts update; then
    rm -f /etc/apt/sources.list.d/ubuntu.sources
    printf 'deb https://old-releases.ubuntu.com/ubuntu/ %s main universe multiverse restricted\ndeb https://old-releases.ubuntu.com/ubuntu/ %s-updates main universe multiverse restricted\n' "$BB_SERIES" "$BB_SERIES" > /etc/apt/sources.list
    apt-get $opts update || exit 11
  fi
  apt-get $opts install -y --no-install-recommends build-essential dpkg-dev devscripts equivs fakeroot ca-certificates || exit 12
  mk-build-deps --install --remove --tool "apt-get $opts -y --no-install-recommends" debian/control || exit 12
  dpkg-checkbuilddeps || exit 13
fi
dpkg-query -W > /results/installed-packages.txt
printf build > /results/phase
DEB_BUILD_OPTIONS=parallel=2 dpkg-buildpackage -b -uc -us
printf artifacts > /results/phase
for file in /build/*.changes /build/*.deb /build/*.ddeb /build/*.buildinfo; do
  if [ -f "$file" ]; then cp "$file" /results/; fi
done
'''
class Builder:
    def __init__(self,workspace,case,run,timeout=3600):self.workspace=workspace;self.case=case;self.run=run;self.timeout=timeout;self.attempt=0
    def __call__(self,candidate):
        self.attempt+=1;out=self.workspace/'output'/('build-%02d'%self.attempt);out.mkdir()
        replay=clean_replay(self.workspace,out/'clean-replay')
        platform=self.case['platform'];arch={'x86_64':'amd64','aarch64':'arm64'}[platform['target_arch']]
        image=CACHES.get(self.case['package']['name'],'ubuntu:'+SERIES[platform['series']])
        inspect=subprocess.run(['docker','image','inspect',image],stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        identity=None
        if inspect.returncode==0:
            info=json.loads(inspect.stdout)[0]
            if info['Architecture']!=arch:image='ubuntu:'+SERIES[platform['series']]
            else:identity=info['Id'];image=identity
        name='bb-evident-'+hashlib.sha256((str(self.workspace)+str(self.attempt)).encode()).hexdigest()[:20]
        cmd=['docker','run','--rm','--name',name,'--platform','linux/'+arch,'--cpus','2','--memory','4g','--pids-limit','1024',
            '-e','DEBIAN_FRONTEND=noninteractive','-e','BB_SERIES='+platform['series'],
            '-v','/etc/ssl/certs/ca-certificates.crt:/host-ca.crt:ro','-v',str(out/'clean-replay/replay')+':/source:ro',
            '-v',str(out)+':/results',image,'timeout',str(self.timeout),'sh','-c',SCRIPT]
        save(out/'launch.json',{'command':cmd,'candidate_hash':candidate,'image':image,'official_environment':False})
        start=time.monotonic();status='environment_error';code=None;artifacts=[]
        try:
            with (out/'build.log').open('wb') as f:proc=subprocess.run(cmd,stdout=f,stderr=subprocess.STDOUT,timeout=self.timeout+120)
            code=proc.returncode;phase=(out/'phase').read_text() if (out/'phase').is_file() else 'starting'
            if code==124:status='timeout'
            elif code:status='build_failed' if phase=='build' else 'environment_error'
            else:
                artifacts=[{'name':p.name,'sha256':sha(p),'bytes':p.stat().st_size} for p in sorted(out.glob('*.deb'))]
                status='success' if artifacts and list(out.glob('*.changes')) else 'environment_error'
        except subprocess.TimeoutExpired:
            subprocess.run(['docker','kill',name],stdout=subprocess.PIPE,stderr=subprocess.STDOUT);status='timeout'
        feedback={'candidate_hash':candidate,'validator':'local_docker_apt_development','status':status,'exit_code':code,
                  'log_path':str(out/'build.log'),'artifacts':artifacts,'image':image,'elapsed_seconds':round(time.monotonic()-start,3),'official_environment':False}
        save(out/'feedback.json',feedback)
        meter_path=self.run/'build-meter.json';meter=json.loads(meter_path.read_text()) if meter_path.exists() else {'attempts':[]}
        meter['attempts'].append({'case_id':self.case['case_id'],'candidate_hash':candidate,'feedback':str(out/'feedback.json'),'status':status});save(meter_path,meter)
        print('build',self.case['case_id'],self.attempt,status,feedback['elapsed_seconds'],flush=True)
        return feedback
