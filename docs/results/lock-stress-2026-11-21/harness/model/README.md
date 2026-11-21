# Model of the sw-sq doorbell protocols

User-space model of `MLX5_SW_SQ_LOCK` 0..3 (see `docs/lock-stress-design.md` §3). One binary per variant:

    g++ -O2 -std=c++17 -pthread -DLOCK=<0..3> [-DRECHECK=0] [-DBROKEN_FLAG] -o m swsq_model.cpp
    ./m <lanes> <slots per lane> <stride 1|claims 0> <ring slots> <cpu list> <claim max> <stops>

e.g. `nice ./m 8 400000 1 2048 1,3,5,7,9,11,13,15 8 4000` (node-1 CPUs; only while no DUT runs: 8 spinning threads).
PASS = no stop with stranded slots, no slot announced before it was written, no doorbell record going backwards.
`-DRECHECK=0` (finding 45's code) and `-DLOCK=1 -DBROKEN_FLAG` are controls that must FAIL.
