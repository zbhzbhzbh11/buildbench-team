use strict;
use warnings;
use JSON::PP;
use Dpkg::Shlibs::SymbolFile;
my @result;
for my $file (@ARGV) {
    if (!-f $file) { push @result, {}; next; }
    my $symbols=Dpkg::Shlibs::SymbolFile->new(file=>$file);
    my %objects;
    for my $name ($symbols->get_sonames()) {
        my @symbols=$symbols->get_symbols($name);
        $objects{$name}=[sort map { $_->{symbol} } @symbols];
    }
    push @result, \%objects;
}
print encode_json(\@result);
