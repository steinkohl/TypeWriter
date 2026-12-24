# BEESAT-1 hack
Keywords: BEESAT, Beesat1, satellite hacking, hacked satellite, recovery, repair, repaired, Rettung, repariert, CubeSat, TU Berlin, PistonMiner

BEESAT-1 is a CubeSat of the Technische Universität Berlin, a cube with edges of 10 centimetres that weighs less than one kilogram. It was launched in 2009 on an Indian rocket into an orbit more than 700 kilometres high. From 2013 on it sent no usable data any more. The hacker PistonMiner repaired it from the ground in 2024, in flight and with the permission of the university. She did it by radio.

## What was broken
At first radiation was thought to be the cause. But it was a software bug: the suspect was the counter for the restarts of the on-board computer, which damaged the memory for the measurement data with zeros.

## How the hack worked
A function for uploading new software had been planned but never finished. So PistonMiner overwrote pointers in the running program by radio and redirected it to her own code. With that a proper update could be uploaded, at only 4.8 kilobits per second and with at most 15 minutes of contact per pass. She tested it before on a replica on the ground made of spare parts, the "Frankenstein-Beesat".

## Result
BEESAT-1 has been working again since September 2024. Even the camera, thought to be dead, takes pictures of the Earth again. It is available for experiments, also for radio amateurs. PistonMiner gave the talk about it at the 38C3 in December 2024: "Hacking yourself a satellite - recovering BEESAT-1".
