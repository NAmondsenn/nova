package nova.phone.wake

import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

/** The fast Fourier transform of [size] numbers, which is a power of two. Any thread may use one, at any time. */
class Fourier(val size: Int) {
    init {
        require(size >= 2 && size and (size - 1) == 0) { "$size isn't a power of two" }
    }

    // The turns of each pass one after another, those which join two halves of so many from that place on, so
    // that each pass reads them in their order. That is much faster than stepping through one long list.
    private val cosines = DoubleArray(size)
    private val sines = DoubleArray(size)

    init {
        var half = 1
        while (half < size) {
            for (index in 0 until half) {
                val angle = -PI * index / half
                cosines[half + index] = cos(angle)
                sines[half + index] = sin(angle)
            }
            half *= 2
        }
    }

    /**
     * Transforms the numbers whose two parts these are, where they stand. With the two the other way round it
     * goes back, to [size] times what there was.
     */
    fun transform(real: DoubleArray, imaginary: DoubleArray) {
        require(real.size == size && imaginary.size == size) { "Only $size numbers, no more and no fewer" }
        sort(real, imaginary)
        var half = 1
        while (half < size) {
            var start = 0
            while (start < size) {
                for (index in 0 until half) {
                    val low = start + index
                    val high = low + half
                    val cosine = cosines[half + index]
                    val sine = sines[half + index]
                    val turnedReal = real[high] * cosine - imaginary[high] * sine
                    val turnedImaginary = real[high] * sine + imaginary[high] * cosine
                    real[high] = real[low] - turnedReal
                    imaginary[high] = imaginary[low] - turnedImaginary
                    real[low] += turnedReal
                    imaginary[low] += turnedImaginary
                }
                start += 2 * half
            }
            half *= 2
        }
    }

    /**
     * How two sounds go together. In place of [first] it leaves how that goes with itself so many samples later,
     * and in place of [second] how [first] goes with [second] so many samples later, both [size] times too large.
     * Each has to end in as many zeros as the furthest place which is looked at, or its end meets its start.
     */
    fun correlate(first: DoubleArray, second: DoubleArray) {
        // Both are real, so one transform does for the two, as its two halves tell them apart.
        transform(first, second)
        for (index in 0..size / 2) {
            val other = (size - index) % size
            val firstReal = (first[index] + first[other]) / 2
            val firstImaginary = (second[index] - second[other]) / 2
            val secondReal = (second[index] + second[other]) / 2
            val secondImaginary = (first[other] - first[index]) / 2
            val power = firstReal * firstReal + firstImaginary * firstImaginary
            val crossReal = secondReal * firstReal + secondImaginary * firstImaginary
            val crossImaginary = secondImaginary * firstReal - secondReal * firstImaginary
            first[index] = power - crossImaginary
            second[index] = crossReal
            first[other] = power + crossImaginary
            second[other] = crossReal
        }
        transform(second, first)
    }

    private fun sort(real: DoubleArray, imaginary: DoubleArray) {
        var other = 0
        for (index in 1 until size) {
            var bit = size / 2
            while (other and bit != 0) {
                other = other xor bit
                bit /= 2
            }
            other = other or bit
            if (index < other) {
                real[index] = real[other].also { real[other] = real[index] }
                imaginary[index] = imaginary[other].also { imaginary[other] = imaginary[index] }
            }
        }
    }
}
